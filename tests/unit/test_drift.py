"""Drift engine: known shifts are flagged, identical or resampled data is not."""

from __future__ import annotations

import numpy as np
import polars as pl
import pytest

from riskstream.monitoring import drift

RNG = np.random.default_rng(7)


def _frame(n: int, seed: int, shift: float = 0.0) -> pl.DataFrame:
    r = np.random.default_rng(seed)
    return pl.DataFrame({
        "amount": r.lognormal(3.0, 1.0, n),
        "age": r.normal(40, 10, n) + shift * 10,
        "flag": (r.random(n) < 0.3 + shift * 0.3).astype(np.float64),
        "sparse": np.where(r.random(n) < 0.5, np.nan, r.normal(0, 1, n)),
        "const": np.ones(n),
    })


def test_psi_of_identical_data_is_zero():
    x = RNG.normal(size=5000)
    assert drift.psi(x, x) == pytest.approx(0.0, abs=1e-9)


def test_psi_of_two_samples_from_one_distribution_is_stable():
    a, b = RNG.normal(size=20000), RNG.normal(size=20000)
    assert drift.psi(a, b) < 0.01


def test_psi_flags_a_one_sd_mean_shift():
    a, b = RNG.normal(size=20000), RNG.normal(loc=1.0, size=20000)
    v = drift.psi(a, b)
    assert v >= drift.PSI_DRIFTED
    assert drift.status(v) == "drifted"


def test_psi_known_value_on_value_bins():
    # reference 50/50 on {0,1}; current 80/20: PSI = (0.8-0.5)ln(1.6) + (0.2-0.5)ln(0.4)
    ref = np.array([0.0, 1.0] * 500)
    cur = np.array([0.0] * 800 + [1.0] * 200)
    expected = 0.3 * np.log(1.6) + (-0.3) * np.log(0.4)
    assert drift.psi(ref, cur) == pytest.approx(expected, rel=1e-6)


def test_unseen_value_and_missing_values_count_as_drift():
    ref = np.array([0.0, 1.0] * 500)
    assert drift.psi(ref, np.full(1000, 7.0)) >= drift.PSI_DRIFTED       # only an unseen value
    assert drift.psi(ref, np.full(1000, np.nan)) >= drift.PSI_DRIFTED    # all missing


def test_all_missing_reference_is_not_evaluated():
    assert drift.psi(np.full(100, np.nan), np.arange(100.0)) is None
    assert drift.status(None) == "not_evaluated"


def test_ks_statistic_matches_a_known_shift_and_zero_for_equal():
    a = np.arange(1000.0)
    assert drift.ks_statistic(a, a) == 0.0
    assert drift.ks_statistic(a, a + 500) == pytest.approx(0.5)


def test_feature_drift_flags_only_the_shifted_columns():
    ref = _frame(20000, 1)
    cur = drift.inject_shift(_frame(20000, 2), ["amount", "age"], shift_sd=1.0)
    rows = {r["feature"]: r for r in drift.feature_drift(ref, cur, list(ref.columns))}
    assert rows["amount"]["status"] == "drifted" and rows["age"]["status"] == "drifted"
    assert rows["flag"]["status"] == "stable" and rows["sparse"]["status"] == "stable"
    assert rows["const"]["status"] == "stable"


def test_feature_drift_orders_most_drifted_first():
    ref = _frame(10000, 1)
    cur = drift.inject_shift(_frame(10000, 2), ["age"], shift_sd=2.0)
    rows = drift.feature_drift(ref, cur, list(ref.columns))
    assert rows[0]["feature"] == "age"


def _window(df: pl.DataFrame, seed: int, p_shift: float = 0.0, fraud_rate: float = 0.03) -> dict:
    r = np.random.default_rng(seed)
    n = len(df)
    p = np.clip(r.beta(1, 30, n) + p_shift, 0, 1)
    d = np.where(p >= 0.4, "DECLINE", np.where(p >= 0.15, "REVIEW", "APPROVE"))
    return {"features": df, "probability": p, "decision": d, "is_fraud": r.random(n) < fraud_rate}


def test_clean_window_is_not_flagged():
    cols = list(_frame(10, 0).columns)
    rep = drift.window_report(_window(_frame(20000, 1), 1), _window(_frame(20000, 2), 2), cols)
    assert rep["features_drifted"] == 0
    assert rep["drifted_share"] == 0.0
    assert rep["score"]["status"] == "stable"
    assert rep["fraud_rate"]["shifted"] is False


def test_injected_drift_is_flagged_in_features_score_and_fraud_rate():
    cols = list(_frame(10, 0).columns)
    cur = _window(drift.inject_shift(_frame(20000, 2), ["amount", "age"], shift_sd=1.5), 2, p_shift=0.1, fraud_rate=0.06)
    rep = drift.window_report(_window(_frame(20000, 1), 1), cur, cols)
    assert {f["feature"] for f in rep["top_features"] if f["status"] == "drifted"} == {"amount", "age"}
    assert rep["drifted_share"] == pytest.approx(2 / 5)
    assert rep["score"]["status"] == "drifted"
    assert rep["decision_mix"]["REVIEW"]["change"] > 0
    assert rep["fraud_rate"]["shifted"] is True


def test_small_window_is_not_evaluated():
    cols = list(_frame(10, 0).columns)
    rep = drift.window_report(_window(_frame(5000, 1), 1), _window(_frame(drift.MIN_WINDOW_ROWS - 1, 2), 2), cols)
    assert rep["evaluated"] is False and "drifted_share" not in rep


def test_window_report_without_truth_omits_fraud_rate():
    cols = list(_frame(10, 0).columns)
    ref, cur = _window(_frame(5000, 1), 1), _window(_frame(5000, 2), 2)
    cur["is_fraud"] = None
    assert "fraud_rate" not in drift.window_report(ref, cur, cols)


def test_two_proportion_z_edge_cases():
    assert drift.two_proportion_z(0.1, 0, 0.2, 10) is None
    assert drift.two_proportion_z(0.0, 100, 0.0, 100) is None
    assert drift.two_proportion_z(0.1, 1000, 0.1, 1000) == pytest.approx(0.0)


def _sample(name: str, **labels):
    from prometheus_client import REGISTRY
    return REGISTRY.get_sample_value(name, labels)


def _rep(start, share, score_psi, evaluated=True, partial=False):
    if not evaluated:
        return {"start_day": start, "evaluated": False, "partial": False}
    return {"start_day": start, "evaluated": True, "partial": partial, "drifted_share": share, "max_psi": 0.5,
            "score": {"psi": score_psi}, "decision_mix": {"REVIEW": {"change": 0.01}}}


def test_gauges_publish_latest_full_window_and_clear_stale_ones():
    from riskstream.monitoring import drift_metrics

    report = {"windows": [_rep(135, 0.02, 0.01), _rep(142, 0.12, 0.30), _rep(149, 0.9, 0.9, partial=True),
                          _rep(156, None, None, evaluated=False)]}
    drift_metrics.publish(report, "ieee_cis", now=100.0)
    assert _sample("riskstream_drift_features_drifted_share", dataset="ieee_cis", window_start_day="135") == 0.02
    assert _sample("riskstream_drift_latest_features_drifted_share", dataset="ieee_cis") == 0.12   # not the partial 0.9
    assert _sample("riskstream_drift_latest_score_psi", dataset="ieee_cis") == 0.30
    assert _sample("riskstream_drift_features_drifted_share", dataset="ieee_cis", window_start_day="149") is None
    assert _sample("riskstream_drift_last_run_timestamp_seconds", dataset="ieee_cis") == 100.0
    drift_metrics.publish({"windows": [_rep(135, 0.0, 0.0)]}, "ieee_cis", now=200.0)
    assert _sample("riskstream_drift_features_drifted_share", dataset="ieee_cis", window_start_day="142") is None
    assert _sample("riskstream_drift_latest_features_drifted_share", dataset="ieee_cis") == 0.0


def test_render_markdown_handles_partial_and_unevaluated_windows():
    w_ok = {"label": "days 0-6", "start_day": 0, "evaluated": True, "partial": True, "rows": 900, "features_drifted": 1,
            "features_evaluated": 5, "drifted_share": 0.2, "max_psi": 0.4,
            "score": {"psi": 0.02, "status": "stable"},
            "decision_mix": {"REVIEW": {"current": 0.03, "change": 0.01}},
            "fraud_rate": {"current": 0.04, "z": 1.5},
            "top_features": [{"feature": "a", "psi": 0.4, "ks": 0.1, "status": "drifted"}]}
    w_small = {"label": "days 7-13", "start_day": 7, "evaluated": False, "rows": 10}
    rep = {"meta": {"model_version": "m", "n_features": 5, "reference_rows": 100, "baseline_days": [0, 1],
                    "baseline_rows": 10, "window_days": 7, "psi_drifted": 0.25, "psi_moderate": 0.1},
           "control_same_distribution": {"drifted": 0, "features": 5, "max_psi": 0.001}, "windows": [w_ok, w_small]}
    md = drift.render_markdown(rep, "T")
    assert "partial week" in md and "not evaluated" in md and "| a | 0.400 |" in md
