"""Performance on matured labels: maturity, observed vs oracle bias, weekly buckets, calibration, edge cases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import numpy as np
import polars as pl
import pytest
from prometheus_client import REGISTRY

from riskstream.labels.process import LabelConfig, plan_labels
from riskstream.models.evaluation import CostMatrix, DecisionThresholds, policy_cost
from riskstream.monitoring import performance_metrics
from riskstream.monitoring.performance import (
    decision_cost,
    mark_maturity,
    render_markdown,
    validate_frame,
    week_index,
    weekly_report,
)

EPOCH = datetime(2026, 1, 1, tzinfo=UTC)
H = timedelta(hours=1)
D = timedelta(days=1)
CM = CostMatrix(fraud_loss_fixed=10.0, fraud_loss_amount_fraction=0.1, false_decline_cost=5.0, review_cost=1.0,
                review_fraud_catch_rate=0.5, false_decline_amount_fraction=0.0)
SCHEMA = {"transaction_id": pl.String, "event_time": pl.Datetime("us", "UTC"), "decision": pl.String,
          "probability": pl.Float64, "amount": pl.Float64, "is_fraud": pl.Boolean, "label_is_fraud": pl.Boolean,
          "label_time": pl.Datetime("us", "UTC"), "period": pl.String}


def frame(rows: list[dict]) -> pl.DataFrame:
    full = [{"transaction_id": f"t{i}", "event_time": EPOCH, "decision": "APPROVE", "probability": 0.1,
             "amount": 100.0, "is_fraud": False, "label_is_fraud": None, "label_time": None, "period": "val"} | r
            for i, r in enumerate(rows)]
    return pl.DataFrame(full, schema=SCHEMA)


def report(rows, as_of=EPOCH + 100 * D, maturity=timedelta(hours=72), limit=0.03, min_matured=1, **kw):
    return weekly_report(frame(rows) if isinstance(rows, list) else rows, epoch=EPOCH, as_of=as_of,
                         maturity=maturity, cost_matrix=CM, review_limit=limit, min_matured=min_matured, **kw)


def cell(decision, fraud, n, label="auto", p=0.1, event=EPOCH, delay=H):
    """n payments. label 'auto' follows the label rules: fraud approved or reviewed is known, the rest not."""
    out = []
    for _ in range(n):
        known = decision != "DECLINE" and (fraud or decision == "REVIEW")
        out.append({"decision": decision, "is_fraud": fraud, "probability": p, "event_time": event,
                    "label_is_fraud": fraud if known else None, "label_time": event + delay if known else None})
    return out


SIX_CELLS = (cell("APPROVE", True, 2) + cell("APPROVE", False, 6) + cell("REVIEW", True, 3)
             + cell("REVIEW", False, 3) + cell("DECLINE", True, 4) + cell("DECLINE", False, 2))


# ------------------------------------------------------------------ maturity

def test_unmatured_payment_is_excluded_from_every_count_and_metric():
    maturity = timedelta(hours=72)
    as_of = EPOCH + maturity
    old = cell("REVIEW", True, 4, event=EPOCH) + cell("REVIEW", False, 4, event=EPOCH)
    # inside the window: an early fraud label has already arrived, but the payment is not matured
    young = cell("REVIEW", True, 5, event=as_of - H, delay=timedelta(minutes=1))
    assert all(r["label_time"] <= as_of for r in young)
    base, with_young = report(old, as_of=as_of, maturity=maturity), report(old + young, as_of=as_of, maturity=maturity)
    o = with_young["overall"]
    assert (o["payments"], o["matured"], o["unmatured_excluded"]) == (13, 8, 5)
    for key in ("observed_payments", "known_fraud", "observed", "oracle", "bias"):
        assert o[key] == base["overall"][key]
    assert o["observed"]["precision"] == 0.5 and o["oracle"]["precision"] == 0.5
    assert o["review_share"] == 1.0 and base["overall"]["unmatured_excluded"] == 0


def test_maturity_boundary_is_inclusive_and_as_of_moves_payments():
    rows = cell("REVIEW", True, 1, event=EPOCH)
    maturity = timedelta(hours=72)
    assert report(rows, as_of=EPOCH + maturity, maturity=maturity)["overall"]["matured"] == 1
    assert report(rows, as_of=EPOCH + maturity - timedelta(microseconds=1), maturity=maturity)["overall"]["matured"] == 0
    assert report(rows, as_of=EPOCH + maturity + H, maturity=maturity)["overall"]["matured"] == 1


def test_label_time_not_available_at_decides_whether_a_label_is_known():
    # matured by a short maturity override, but the chargeback is only known 10 days after the payment
    late = cell("APPROVE", True, 2, event=EPOCH, delay=10 * D)
    rows = late + cell("REVIEW", True, 2) + cell("REVIEW", False, 1)
    as_of = EPOCH + 5 * D
    early = report(rows, as_of=as_of, maturity=timedelta(hours=24))["overall"]
    assert early["known_fraud"] == 2                      # the two late approved-fraud labels are not known yet
    assert early["observed"]["recall"] == 1.0             # looks perfect: the missed fraud is not visible
    assert early["oracle"]["recall_review"] == pytest.approx(0.5)
    assert early["bias"]["recall"] == pytest.approx(-0.5)
    later = report(rows, as_of=EPOCH + 11 * D, maturity=timedelta(hours=24))["overall"]
    assert later["known_fraud"] == 4 and later["observed"]["recall"] == pytest.approx(0.5)
    assert later["bias"]["recall"] == pytest.approx(0.0)


def test_mark_maturity_flags():
    f = mark_maturity(frame(cell("APPROVE", True, 1, delay=2 * D)), EPOCH + D, timedelta(hours=12))
    assert f["matured"].to_list() == [True] and f["known_fraud"].to_list() == [False]


# ------------------------------------------------------------------ bias oracle

def test_bias_oracle_on_a_hand_counted_frame():
    o = report(SIX_CELLS)["overall"]
    assert o["matured"] == 20 and o["observed_payments"] == 14 and o["known_fraud"] == 5
    ob, orc, bias = o["observed"], o["oracle"], o["bias"]
    assert ob["precision"] == pytest.approx(3 / 6)
    assert ob["recall"] == pytest.approx(3 / 5)              # declined fraud is absent from the denominator
    assert orc["precision"] == pytest.approx(3 / 6)
    assert orc["precision_flagged"] == pytest.approx(7 / 12)
    assert orc["recall_review"] == pytest.approx(3 / 9)
    assert orc["recall_flagged"] == pytest.approx(7 / 9)
    assert bias["precision"] == pytest.approx(0.0)
    assert bias["recall"] == pytest.approx(3 / 9 - 3 / 5)
    # fraud loss 10 + 0.1 * 100 = 20; review leakage (1 - 0.5); review cost 1; false decline 5
    assert ob["cost"]["approved_fraud_loss"] == 40 and ob["cost"]["reviewed_fraud_leakage"] == 30
    assert ob["cost"]["review_cost"] == 6 and ob["cost"]["false_decline_cost"] is None
    assert ob["cost_total"] == 76 and orc["cost_total"] == 86
    assert bias["cost"] == pytest.approx(orc["cost"]["false_decline_cost"]) == pytest.approx(10.0)
    assert ob["cost_per_payment"] == pytest.approx(76 / 20) and orc["cost_per_payment"] == pytest.approx(86 / 20)


def test_decision_cost_matches_policy_cost():
    rng = np.random.default_rng(3)
    p, amount = rng.random(500), rng.random(500) * 900
    y = (rng.random(500) < p * 0.5).astype(int)
    th = DecisionThresholds(review=0.4, decline=0.8)
    names = np.array(["APPROVE", "REVIEW", "DECLINE"])[th.decide(p)]
    cm = CostMatrix(fraud_loss_fixed=10, fraud_loss_amount_fraction=0.2, false_decline_cost=3, review_cost=2,
                    review_fraud_catch_rate=0.9, false_decline_amount_fraction=0.01)
    ref, got = policy_cost(y, p, amount, th, cm), decision_cost(names, y, amount, cm)
    assert got["total_cost"] == pytest.approx(ref["total_cost"])
    for k, v in ref["components"].items():
        assert got[k] == pytest.approx(v)


def test_end_to_end_with_the_real_label_process():
    n = 6000
    rng = np.random.default_rng(1)
    pay = pl.DataFrame({
        "transaction_id": [f"ps_{i:07d}" for i in range(n)],
        "event_time": [EPOCH + timedelta(hours=int(i % 400)) for i in range(n)],
        "decision": rng.choice(["APPROVE", "REVIEW", "DECLINE"], n, p=[0.85, 0.05, 0.10]),
        "is_fraud": rng.random(n) < 0.1,
    }).with_columns(pl.col("event_time").dt.cast_time_unit("us"))
    cfg = LabelConfig.load("paysim")
    plan = plan_labels(pay, cfg)
    f = pay.join(plan.select("transaction_id", "label_is_fraud", "label_time"), on="transaction_id").with_columns(
        pl.lit(0.1).alias("probability"), pl.lit(50.0).alias("amount"), pl.lit("val").alias("period"))
    o = report(f, as_of=EPOCH + 60 * D, maturity=timedelta(hours=cfg.chargeback.max_hours), min_matured=200)["overall"]
    assert o["unmatured_excluded"] == 0
    assert o["observed"]["precision"] == pytest.approx(o["oracle"]["precision"])
    assert o["oracle"]["recall_review"] < o["observed"]["recall"]          # only declines differ
    assert o["bias"]["cost"] > 0


# ------------------------------------------------------------------ weekly bucketing

def test_week_index_boundaries():
    s = pl.Series([EPOCH + 7 * D - timedelta(microseconds=1), EPOCH + 7 * D, EPOCH, EPOCH - timedelta(microseconds=1)],
                  dtype=pl.Datetime("us", "UTC"))
    assert week_index(s, EPOCH).to_list() == [0, 1, 0, -1]


def test_weekly_buckets_gap_and_sums():
    rows = (cell("REVIEW", True, 2, event=EPOCH + 3 * D) + cell("APPROVE", False, 3, event=EPOCH + 7 * D - timedelta(microseconds=1))
            + cell("REVIEW", False, 4, event=EPOCH + 7 * D) + cell("DECLINE", True, 1, event=EPOCH + 22 * D))
    rep = report(rows)
    weeks = {w["week"]: w for w in rep["weeks"]}
    assert sorted(weeks) == [0, 1, 3]                         # week 2 has no payments, so no row
    assert weeks[0]["payments"] == 5 and weeks[1]["payments"] == 4 and weeks[3]["payments"] == 1
    assert weeks[1]["week_start"] == "2026-01-08" and weeks[0]["periods"] == ["val"]
    for key in ("payments", "matured", "unmatured_excluded"):
        assert sum(w[key] for w in rep["weeks"]) == rep["overall"][key]


def test_partial_first_week_is_reported_as_is():
    rep = report(cell("REVIEW", True, 1, event=EPOCH + 6 * D), as_of=EPOCH + 30 * D)
    assert [w["week"] for w in rep["weeks"]] == [0] and rep["weeks"][0]["matured"] == 1


def test_week_with_too_few_matured_payments_keeps_counts_and_nulls_metrics():
    rep = report(cell("REVIEW", True, 5), min_matured=200)
    w = rep["weeks"][0]
    assert w["insufficient"] and w["payments"] == 5 and w["matured"] == 5 and w["known_fraud"] == 5
    assert w["observed"]["precision"] is None and w["oracle"]["cost_per_payment"] is None
    assert w["review_share"] == 1.0
    assert rep["overall"]["observed"]["precision"] == 1.0     # overall is not subject to the weekly minimum


# ------------------------------------------------------------------ review share

def test_review_share_uses_all_payments_and_compares_with_the_limit():
    rows = (cell("REVIEW", False, 1) + cell("APPROVE", False, 3)
            + cell("REVIEW", False, 2, event=EPOCH + 99 * D))        # unmatured at as_of = day 100, 72 h maturity
    rows += cell("APPROVE", False, 94, event=EPOCH + 99 * D + 20 * H)
    rep = report(rows, as_of=EPOCH + 100 * D - H, limit=0.03)
    w0, w14 = rep["weeks"][0], rep["weeks"][-1]
    assert w0["review_share"] == pytest.approx(0.25) and w0["over_limit"] is True
    assert w14["payments"] == 96 and w14["matured"] == 0
    assert w14["review_share"] == pytest.approx(2 / 96) and w14["over_limit"] is False
    none = report(rows, limit=None)["weeks"][0]
    assert none["over_limit"] is None and none["review_limit"] is None


# ------------------------------------------------------------------ calibration

def test_calibration_of_a_calibrated_sample_and_observed_view_excludes_declines():
    rng = np.random.default_rng(5)
    n = 4000
    p = rng.random(n) * 0.2
    fraud = rng.random(n) < p
    rows = [{"decision": "DECLINE" if pi > 0.18 else "APPROVE", "probability": float(pi), "is_fraud": bool(fi),
             "label_is_fraud": bool(fi) if pi <= 0.18 and fi else None,
             "label_time": EPOCH + H if pi <= 0.18 and fi else None} for pi, fi in zip(p, fraud, strict=True)]
    cal = report(rows, min_matured=1)["overall"]["calibration"]
    assert abs(cal["oracle"]["gap"]) < 0.01
    assert cal["oracle"]["detail"]["ece"] < 0.02 and cal["observed"]["detail"]["brier"] > 0
    assert cal["observed"]["mean_predicted"] < cal["oracle"]["mean_predicted"]   # declined (high) scores are missing
    assert cal["observed"]["detail"]["bins"] and sum(b["count"] for b in cal["observed"]["detail"]["bins"]) \
        == int((p <= 0.18).sum())


# ------------------------------------------------------------------ empty and edge cases

def test_empty_frame_gives_a_valid_report():
    rep = report(frame([]))
    assert rep["weeks"] == [] and rep["overall"]["payments"] == 0
    assert rep["overall"]["observed"]["precision"] is None and rep["overall"]["review_share"] is None
    assert "By scoring week" in render_markdown(rep)


def test_all_unmatured_gives_null_metrics_not_an_error():
    rep = report(cell("REVIEW", True, 3), as_of=EPOCH + H)
    o = rep["overall"]
    assert o["matured"] == 0 and o["unmatured_excluded"] == 3 and o["observed"]["precision"] is None
    assert o["calibration"]["oracle"]["gap"] is None and o["review_share"] == 1.0


def test_no_fraud_means_no_recall_and_no_review_means_no_precision():
    o = report(cell("REVIEW", False, 2) + cell("APPROVE", False, 2))["overall"]
    assert o["observed"]["recall"] is None and o["oracle"]["recall_flagged"] is None
    assert o["observed"]["precision"] == 0.0
    o = report(cell("APPROVE", True, 2) + cell("APPROVE", False, 2))["overall"]
    assert o["observed"]["precision"] is None and o["oracle"]["precision"] is None
    assert o["observed"]["recall"] == 0.0


def test_payments_without_truth_are_left_out_of_the_oracle_only():
    rows = cell("REVIEW", True, 2) + [{"decision": "REVIEW", "is_fraud": None}]
    rep = report(rows)
    assert rep["meta"]["payments_without_truth"] == 1
    assert rep["overall"]["oracle"]["payments_with_truth"] == 2 and rep["overall"]["matured"] == 3


def test_single_week_and_markdown_render():
    rep = report(SIX_CELLS)
    assert len(rep["weeks"]) == 1
    md = render_markdown(rep)
    assert "REVIEW precision" in md and "simulated" in md and "2026-01-01" in md


def test_invalid_input_is_rejected():
    with pytest.raises(ValueError, match="unknown decisions"):
        validate_frame(frame([{"decision": "BLOCK"}]))
    with pytest.raises(ValueError, match="probability"):
        validate_frame(frame([{"probability": 1.5}]))
    with pytest.raises(ValueError, match="probability"):
        validate_frame(frame([{"probability": None}]))
    with pytest.raises(ValueError, match="missing columns"):
        validate_frame(frame([{}]).drop("amount"))
    with pytest.raises(ValueError, match="unique"):
        validate_frame(frame([{"transaction_id": "a"}, {"transaction_id": "a"}]))
    with pytest.raises(ValueError, match="maturity"):
        report(cell("REVIEW", True, 1), maturity=timedelta(hours=-1))


# ------------------------------------------------------------------ gauges

def _sample(name, **labels):
    return REGISTRY.get_sample_value(name, labels)


def test_gauges_publish_values_and_drop_stale_weeks_and_none():
    rows = cell("REVIEW", True, 2, event=EPOCH) + cell("REVIEW", False, 2, event=EPOCH) \
        + cell("APPROVE", False, 4, event=EPOCH + 8 * D)
    rep = report(rows)
    performance_metrics.publish(rep, "ieee_cis", now=1234.0)
    lab = {"dataset": "ieee_cis", "week_start": "2026-01-01"}
    assert _sample("riskstream_perf_precision", **lab, view="observed") == 0.5
    assert _sample("riskstream_perf_review_share", **lab) == 1.0
    assert _sample("riskstream_perf_matured_payments", **lab) == 4.0
    assert _sample("riskstream_perf_review_queue_limit", dataset="ieee_cis") == 0.03
    assert _sample("riskstream_perf_last_run_timestamp_seconds", dataset="ieee_cis") == 1234.0
    week2 = {"dataset": "ieee_cis", "week_start": "2026-01-08"}
    assert _sample("riskstream_perf_precision", **week2, view="observed") is None     # no REVIEW: None skipped
    assert _sample("riskstream_perf_review_share", **week2) == 0.0
    performance_metrics.publish(report(rows[4:]), "ieee_cis", now=5.0)
    assert _sample("riskstream_perf_precision", **lab, view="observed") is None        # stale week removed
    assert _sample("riskstream_perf_last_run_timestamp_seconds", dataset="ieee_cis") == 5.0
