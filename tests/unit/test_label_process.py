"""The simulated label process: delays, decision rules, determinism and gating by simulated time."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import polars as pl
import pytest

from riskstream.config import load_config
from riskstream.labels.process import (
    REASONS,
    DelayProfile,
    LabelConfig,
    due_by,
    plan_labels,
    review_catch_rate,
    summarize,
    uniform,
)

T0 = datetime(2026, 1, 1, tzinfo=UTC)
PAYSIM = LabelConfig.load("paysim")


def payments(n: int = 6000, seed: int = 0, fraud_rate: float = 0.1, probs=(0.9, 0.05, 0.05)) -> pl.DataFrame:
    rng = np.random.default_rng(seed)
    return pl.DataFrame({
        "transaction_id": [f"ps_{i:07d}" for i in range(n)],
        "event_time": [T0 + timedelta(hours=int(i % 500)) for i in range(n)],
        "decision": rng.choice(["APPROVE", "REVIEW", "DECLINE"], n, p=list(probs)),
        "is_fraud": rng.random(n) < fraud_rate,
    }).with_columns(pl.col("event_time").dt.cast_time_unit("us"))


# ------------------------------------------------------------------ randomness

def test_uniform_is_stable_and_in_open_interval():
    ids = [f"t{i}" for i in range(2000)]
    a, b = uniform(ids, 7, "delay"), uniform(ids, 7, "delay")
    assert np.array_equal(a, b)
    assert a.min() > 0.0 and a.max() < 1.0
    assert abs(a.mean() - 0.5) < 0.03
    assert not np.array_equal(a, uniform(ids, 8, "delay"))        # seed matters
    assert not np.array_equal(a, uniform(ids, 7, "analyst"))      # purpose matters
    # Pinned values: an accidental change of the hash or its inputs would silently change every label ever sent,
    # and break idempotent resends (a different delay or outcome for a payment that already has a label).
    assert uniform(["ps_0000000", "ps_0000001", "ps_6266285"], 7, "delay").tolist() == pytest.approx(
        [0.3958040086397004, 0.0914787684042015, 0.5997863218610091], abs=1e-12)
    assert uniform(["ps_0000000"], 7, "analyst_catch")[0] == pytest.approx(0.7024248201354673, abs=1e-12)


def test_uniform_of_a_payment_does_not_depend_on_the_batch():
    ids = [f"t{i}" for i in range(50)]
    full = uniform(ids, 7, "delay")
    assert uniform(ids[10:20], 7, "delay").tolist() == full[10:20].tolist()
    assert uniform(list(reversed(ids)), 7, "delay").tolist() == full[::-1].tolist()


# ------------------------------------------------------------------ delay distribution

def test_delay_profile_validation():
    for bad in ({"median_hours": 12, "sigma": 0.9, "min_hours": 20, "max_hours": 72},
                {"median_hours": 12, "sigma": 0.9, "min_hours": 2, "max_hours": 10},
                {"median_hours": 12, "sigma": 0.0, "min_hours": 2, "max_hours": 72},
                {"median_hours": 12, "sigma": 0.9, "min_hours": 0, "max_hours": 72}):
        with pytest.raises(ValueError):
            DelayProfile(**bad)


@pytest.mark.parametrize("dataset", ["paysim", "synthetic", "ieee_cis"])
def test_delays_stay_in_bounds_with_no_pileup_at_the_edges(dataset):
    cfg = LabelConfig.load(dataset)
    for prof in (cfg.chargeback, cfg.analyst_review):
        d = prof.sample(np.random.default_rng(1).random(50_000))
        assert d.min() >= prof.min_hours and d.max() <= prof.max_hours
        # truncation by rescaling: no artificial point mass at the bounds (clipping would put ~2% there)
        assert (d <= prof.min_hours * 1.0001).mean() < 0.002
        assert (d >= prof.max_hours * 0.9999).mean() < 0.002


def test_delay_median_and_long_tail():
    d = PAYSIM.chargeback.sample(np.random.default_rng(2).random(100_000))
    assert d.min() >= 2 and d.max() <= 72
    assert abs(np.median(d) - 12) < 1.0                               # symmetric bounds in log space: median kept
    assert np.quantile(d, 0.9) > 2 * np.median(d) * 0.9               # a long tail, not a tight cluster
    ieee = LabelConfig.load("ieee_cis").chargeback.sample(np.random.default_rng(3).random(100_000))
    assert 24 <= ieee.min() and ieee.max() <= 720 and 100 < np.median(ieee) < 160


def test_profiles_per_dataset():
    assert LabelConfig.load("synthetic").chargeback == PAYSIM.chargeback
    assert LabelConfig.load("ieee_cis").chargeback.median_hours == 10 * PAYSIM.chargeback.median_hours   # days vs hours
    with pytest.raises(ValueError, match="No label profile"):
        LabelConfig.load("nope")


# ------------------------------------------------------------------ decision rules

def test_decline_never_gets_a_label_and_legit_approvals_are_unlabelled():
    p = payments()
    plan = plan_labels(p, PAYSIM, catch_rate=0.95).join(p.select("transaction_id", "decision", "is_fraud"), on="transaction_id")
    declined = plan.filter(pl.col("decision") == "DECLINE")
    assert declined["label_time"].null_count() == len(declined) > 0
    assert set(declined["reason"]) == {"declined_outcome_unobserved"}
    legit_approved = plan.filter((pl.col("decision") == "APPROVE") & ~pl.col("is_fraud"))
    assert legit_approved["label_time"].null_count() == len(legit_approved) > 0
    assert set(legit_approved["reason"]) == {"approved_legitimate_unlabelled"}


def test_approved_fraud_comes_back_as_a_chargeback_label():
    p = payments()
    plan = plan_labels(p, PAYSIM, catch_rate=0.95).join(p.select("transaction_id", "decision", "is_fraud"), on="transaction_id")
    af = plan.filter((pl.col("decision") == "APPROVE") & pl.col("is_fraud"))
    assert len(af) > 100
    assert af["label_is_fraud"].all() and set(af["source"]) == {"chargeback"}
    assert set(af["reason"]) == {"approved_fraud_chargeback"}
    assert af["delay_hours"].min() >= 2 and af["delay_hours"].max() <= 72


def test_review_is_resolved_by_an_analyst_in_both_directions():
    p = payments(n=20000, probs=(0.7, 0.25, 0.05))
    plan = plan_labels(p, PAYSIM, catch_rate=0.95).join(p.select("transaction_id", "decision", "is_fraud"), on="transaction_id")
    rv = plan.filter(pl.col("decision") == "REVIEW")
    legit = rv.filter(~pl.col("is_fraud"))
    assert len(legit) > 500 and not legit["label_is_fraud"].any()
    assert set(legit["source"]) == {"analyst_review"} and set(legit["reason"]) == {"review_legitimate_confirmed"}
    fraud = rv.filter(pl.col("is_fraud"))
    caught = fraud.filter(pl.col("reason") == "review_fraud_caught")
    missed = fraud.filter(pl.col("reason") == "review_fraud_missed_chargeback")
    assert len(caught) + len(missed) == len(fraud)
    assert caught["label_is_fraud"].all() and set(caught["source"]) == {"analyst_review"}
    assert missed["label_is_fraud"].all() and set(missed["source"]) == {"chargeback"}
    assert abs(len(caught) / len(fraud) - 0.95) < 0.03                         # the catch rate is honoured
    # analysts are faster than chargebacks
    assert caught["delay_hours"].max() <= 24 and caught["delay_hours"].median() < missed["delay_hours"].median()


@pytest.mark.parametrize("rate", [0.0, 1.0])
def test_catch_rate_extremes(rate):
    p = payments(n=8000, probs=(0.5, 0.45, 0.05), fraud_rate=0.3)
    plan = plan_labels(p, PAYSIM, catch_rate=rate)
    n_caught = int((plan["reason"] == "review_fraud_caught").sum())
    n_missed = int((plan["reason"] == "review_fraud_missed_chargeback").sum())
    assert (n_missed == 0) if rate == 1.0 else (n_caught == 0)
    assert n_caught + n_missed > 100


def test_catch_rate_comes_from_the_cost_policy():
    cfg = load_config("thresholds")["cost_matrix"]["review_fraud_catch_rate"]
    assert review_catch_rate("paysim") == cfg == 0.95
    assert review_catch_rate("ieee_cis") == 0.95


def test_every_payment_has_exactly_one_known_reason():
    plan = plan_labels(payments(), PAYSIM, catch_rate=0.95)
    assert set(plan["reason"]) <= set(REASONS) and plan["reason"].null_count() == 0
    labelled = plan.filter(pl.col("label_time").is_not_null())
    # a label is either complete or absent: never half of one
    assert labelled.select(pl.all_horizontal(pl.col("label_is_fraud").is_not_null(), pl.col("source").is_not_null(),
                                             pl.col("delay_hours").is_not_null())).to_series().all()
    unl = plan.filter(pl.col("label_time").is_null())
    assert unl["label_is_fraud"].null_count() == unl["source"].null_count() == unl["delay_hours"].null_count() == len(unl)


def test_label_time_is_event_time_plus_delay():
    p = payments(n=500, fraud_rate=0.5)
    plan = plan_labels(p, PAYSIM, catch_rate=0.95).join(p.select("transaction_id", "event_time"), on="transaction_id")
    lab = plan.filter(pl.col("label_time").is_not_null())
    delta_h = (lab["label_time"] - lab["event_time"]).dt.total_microseconds().to_numpy() / 3.6e9
    assert np.allclose(delta_h, lab["delay_hours"].to_numpy(), atol=1e-5)
    assert (lab["label_time"] > lab["event_time"]).all()


# ------------------------------------------------------------------ determinism

def test_plan_is_deterministic_and_independent_of_batch_and_order():
    p = payments(n=3000)
    a = plan_labels(p, PAYSIM, 0.95)
    assert a.equals(plan_labels(p, PAYSIM, 0.95))
    sub = p.slice(500, 700)
    b = plan_labels(sub, PAYSIM, 0.95)
    assert b.equals(a.slice(500, 700))                                   # same payment, same label in any batch
    shuffled = p.sample(fraction=1.0, shuffle=True, seed=3)
    c = plan_labels(shuffled, PAYSIM, 0.95).sort("transaction_id")
    assert c.equals(a.sort("transaction_id"))
    other_seed = LabelConfig.load("paysim", {"seed": 99})
    assert not plan_labels(p, other_seed, 0.95)["delay_hours"].equals(a["delay_hours"])


# ------------------------------------------------------------------ simulated time

def test_due_by_gates_on_label_time_and_grows_with_time():
    p = payments(n=4000, fraud_rate=0.3)
    plan = plan_labels(p, PAYSIM, 0.95)
    total = int(plan["label_time"].is_not_null().sum())
    counts = [len(due_by(plan, T0 + timedelta(hours=h))) for h in (0, 100, 300, 600, 10_000)]
    assert counts[0] == 0 and counts == sorted(counts) and counts[-1] == total
    assert 0 < counts[2] < total                                          # part of the labels are still unknown
    cutoff = T0 + timedelta(hours=300)
    d = due_by(plan, cutoff)
    assert (d["label_time"] <= cutoff).all()
    assert (plan.filter(pl.col("label_time") > cutoff)["label_time"] > cutoff).all()


def test_summary_adds_up():
    plan = plan_labels(payments(), PAYSIM, 0.95)
    s = summarize(plan, T0 + timedelta(hours=250))
    assert sum(s["by_reason"].values()) == s["payments"] == len(plan)
    assert s["labelled_eventually"] == sum(s["by_source"].values())
    assert s["due_at_as_of"] + s["not_yet_known_at_as_of"] == s["labelled_eventually"]
    assert s["delay_hours"]["min"] >= 1 and s["delay_hours"]["max"] <= 72


# ------------------------------------------------------------------ input checks

@pytest.mark.parametrize("mutate,msg", [
    (lambda d: d.drop("decision"), "missing columns"),
    (lambda d: d.with_columns(pl.lit("MAYBE").alias("decision")), "unknown decisions"),
    (lambda d: d.with_columns(pl.lit("x").alias("transaction_id")), "unique"),
    (lambda d: d.with_columns(pl.when(pl.int_range(pl.len()) == 0).then(None).otherwise(pl.col("is_fraud")).alias("is_fraud")),
     "must not be null"),
])
def test_bad_inputs_are_rejected(mutate, msg):
    with pytest.raises(ValueError, match=msg):
        plan_labels(mutate(payments(n=100)), PAYSIM, 0.95)


def test_bad_catch_rate_rejected():
    with pytest.raises(ValueError, match="catch_rate"):
        plan_labels(payments(n=50), PAYSIM, catch_rate=1.5)
