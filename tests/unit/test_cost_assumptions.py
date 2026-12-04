"""Per-dataset cost assumptions: file selection, derivations, sources and scenario mechanics."""

from __future__ import annotations

from dataclasses import fields

import numpy as np
import pytest

from riskstream.config import load_config, thresholds_config
from riskstream.models.evaluation import CostMatrix
from riskstream.training.policy import render_policy_report, tune_for_scores

COST_FIELDS = {f.name for f in fields(CostMatrix)}
KINDS = ("sourced", "derived", "assumed")


def ieee() -> dict:
    return thresholds_config("ieee_cis")


# ------------------------------------------------------------------ which file applies

def test_paysim_and_synthetic_keep_the_original_costs():
    base = load_config("thresholds")
    assert thresholds_config("paysim") == base == thresholds_config("synthetic") == thresholds_config(None)
    assert CostMatrix.from_config() == CostMatrix.from_config(dataset="paysim")
    assert CostMatrix.from_config().false_decline_cost == 25.0


def test_ieee_cis_has_its_own_costs_and_overrides_work():
    cm = CostMatrix.from_config(dataset="ieee_cis")
    assert (cm.fraud_loss_fixed, cm.fraud_loss_amount_fraction) == (25.0, 1.0)
    assert (cm.false_decline_cost, cm.false_decline_amount_fraction) == (20.0, 0.33)
    assert (cm.review_cost, cm.review_fraud_catch_rate) == (7.0, 0.95)
    assert CostMatrix.from_config({"review_cost": 1.0}, dataset="ieee_cis").review_cost == 1.0
    assert ieee()["policy_version"] != load_config("thresholds")["policy_version"]
    assert ieee()["policy"]["max_review_rate"] == 0.03


# ------------------------------------------------------------------ derived numbers are reproducible

def test_derived_costs_match_their_inputs():
    c, d = ieee(), ieee()["derivation"]
    fd = d["false_decline_cost"]
    value = (fd["churn_probability"] * fd["future_orders_lost"] * fd["median_legit_order_usd"] * fd["gross_margin"]
             + fd["support_contact_usd"])
    assert value == pytest.approx(fd["result_before_rounding"], abs=0.005)
    assert round(value) == c["cost_matrix"]["false_decline_cost"]
    assert fd["gross_margin"] == c["cost_matrix"]["false_decline_amount_fraction"]

    rc = d["review_cost"]
    value = rc["minutes_per_review"] / 60 * rc["loaded_analyst_usd_per_hour"]
    assert value == pytest.approx(rc["result_before_rounding"], abs=0.005)
    assert round(value) == c["cost_matrix"]["review_cost"]

    cap = d["max_review_rate"]
    value = cap["analysts"] * cap["shift_hours"] * 60 / cap["minutes_per_review"] / cap["payments_per_day"]
    assert value == pytest.approx(cap["result_before_rounding"], abs=0.00005)
    assert round(value, 2) == c["policy"]["max_review_rate"]
    assert cap["minutes_per_review"] == rc["minutes_per_review"]
    assert fd["support_contact_usd"] == pytest.approx(6 / 60 * 40)  # 6 minutes at 40 USD/h


def test_churn_input_sits_inside_the_cited_survey_range():
    assert 0.27 <= ieee()["derivation"]["false_decline_cost"]["churn_probability"] <= 0.42


# ------------------------------------------------------------------ every number has a stated basis

def test_every_cost_parameter_has_a_basis_with_sources():
    c = ieee()
    basis = {b["parameter"]: b for b in c["cost_basis"]}
    expected = COST_FIELDS | {"max_review_rate"}
    assert set(basis) == expected, f"missing {expected - set(basis)}, extra {set(basis) - expected}"
    for name, b in basis.items():
        assert b["kind"].split(" ")[0] in KINDS, (name, b["kind"])
        assert b["basis"].strip(), name
        assert all(u.startswith("https://") for u in b["sources"]), name
        if not b["kind"].startswith("assumed"):
            assert b["sources"], f"{name} is not marked assumed but cites no source"
    assert basis["review_fraud_catch_rate"]["kind"].startswith("assumed")


# ------------------------------------------------------------------ scenarios

def test_scenarios_are_well_formed():
    names = [s["name"] for s in ieee()["sensitivity"]]
    assert names[0] == "baseline" and len(names) == len(set(names))
    for s in ieee()["sensitivity"]:
        assert set(s) - {"name"} <= COST_FIELDS | {"max_review_rate"}, s
    by = {s["name"]: s for s in ieee()["sensitivity"]}
    # The scenarios that bracket the assumptions stated in the cost basis
    assert by["fraud_total_cost_4_61x"]["fraud_loss_amount_fraction"] == 4.61
    assert by["high_margin_merchant"]["false_decline_amount_fraction"] == 0.65
    assert by["paysim_costs"]["false_decline_amount_fraction"] == 0.02
    assert by["weaker_reviewers"]["review_fraud_catch_rate"] == 0.80
    assert by["review_capacity_10pct"]["max_review_rate"] == 0.10


def _scores(n: int = 6000, seed: int = 0):
    rng = np.random.default_rng(seed)
    y = (rng.random(n) < 0.035).astype(np.int8)
    p = np.clip(np.where(y == 1, rng.beta(3, 6, n), rng.beta(1, 25, n)), 0, 1)
    amount = np.round(rng.lognormal(4.2, 1.0, n), 2)
    return y, p, amount


def test_tuning_applies_each_scenario_and_respects_review_capacity():
    y, p, amount = _scores()
    out = tune_for_scores(y, p, amount, ieee(), "ieee_cis")["scenarios"]
    assert [s["name"] for s in out] == [s["name"] for s in ieee()["sensitivity"]]
    by = {s["name"]: s for s in out}
    for s in out:
        assert s["rates"]["review"] <= s["max_review_rate"] + 1e-9, s["name"]
    assert by["baseline"]["max_review_rate"] == 0.03
    assert by["review_capacity_1pct"]["max_review_rate"] == 0.01
    assert by["review_capacity_10pct"]["cost_matrix"] == by["baseline"]["cost_matrix"]
    assert by["slow_reviews"]["cost_matrix"]["review_cost"] == 20.0
    # A larger queue allowed -> the optimizer may use it, never less than a smaller allowance
    assert by["review_capacity_10pct"]["total_cost"] <= by["baseline"]["total_cost"] + 1e-6
    assert by["baseline"]["total_cost"] <= by["review_capacity_1pct"]["total_cost"] + 1e-6


def test_costlier_fraud_never_approves_more_fraud():
    y, p, amount = _scores()
    out = {s["name"]: s for s in tune_for_scores(y, p, amount, ieee(), "ieee_cis")["scenarios"]}
    assert out["fraud_total_cost_4_61x"]["fraud_outcomes"]["approved"] <= out["baseline"]["fraud_outcomes"]["approved"]
    assert out["fraud_goods_cost_only"]["fraud_outcomes"]["approved"] >= out["baseline"]["fraud_outcomes"]["approved"]


def test_paysim_tuning_is_unchanged_by_the_new_mechanism():
    y, p, amount = _scores(seed=3)
    cfg = thresholds_config("paysim")
    by = {s["name"]: s for s in tune_for_scores(y, p, amount, cfg, "paysim")["scenarios"]}
    assert set(by) == {s["name"] for s in cfg["sensitivity"]}
    assert by["baseline"]["max_review_rate"] == cfg["policy"]["max_review_rate"] == 0.02
    assert by["baseline"]["cost_matrix"]["false_decline_cost"] == 25.0


def test_policy_report_shows_sources_and_scenario_capacity():
    y, p, amount = _scores()
    tuned = tune_for_scores(y, p, amount, ieee(), "ieee_cis")["scenarios"]
    base = tuned[0]
    block = {k: base[k] for k in ("total_cost", "rates", "fraud_outcomes", "components",
                                  "cost_reduction_vs_approve_all", "fraud_amount_caught_share")}
    policy = {
        "policy_version": "ieee-1.0.0", "owner": "x", "model_version": "m", "thresholds": base["thresholds"],
        "cost_matrix": base["cost_matrix"], "max_review_rate": 0.03, "currency": "USD",
        "cost_basis": ieee()["cost_basis"], "tuned_on": {"rows": len(y), "fraud": int(y.sum())},
        "val": block, "test": block, "approval": {"status": "unapproved"},
        "sensitivity_val": [{k: s[k] for k in ("name", "overrides", "thresholds", "total_cost", "rates", "fraud_outcomes",
                                               "max_review_rate", "cost_reduction_vs_approve_all",
                                               "fraud_amount_caught_share")} for s in tuned],
    }
    text = render_policy_report(policy, False, "IEEE-CIS is real.")
    assert "## Where each cost comes from" in text and "https://chargeflow.io" in text
    assert "`review_fraud_catch_rate` | 0.95 | assumed" in text
    assert "review_capacity_10pct" in text and "| 10% |" in text and "queue limit" in text
