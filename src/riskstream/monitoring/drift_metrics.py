"""Gauges for the drift report, served by ``drift-report --metrics-port``.

Like the performance gauges these describe the last batch run, not live traffic. The ``latest_*`` gauges describe
the newest evaluated window and drive the alerts; ``last_run_timestamp_seconds`` lets the alert rules ignore a stale
run. Per-window gauges use the window's first day as a label (about 20 values on IEEE-CIS), so cardinality is bounded.
"""

from __future__ import annotations

import time
from typing import Any

from prometheus_client import Gauge

_WINDOW = ["dataset", "window_start_day"]

DRIFTED_SHARE = Gauge("riskstream_drift_features_drifted_share", "Share of features with PSI >= 0.25 in the window", _WINDOW)
SCORE_PSI = Gauge("riskstream_drift_score_psi", "PSI of the model score against the baseline window", _WINDOW)
MAX_PSI = Gauge("riskstream_drift_max_feature_psi", "Largest feature PSI in the window", _WINDOW)
REVIEW_CHANGE = Gauge("riskstream_drift_review_share_change", "REVIEW share in the window minus the baseline's", _WINDOW)
LATEST_SHARE = Gauge("riskstream_drift_latest_features_drifted_share",
                     "Drifted-feature share of the newest evaluated window", ["dataset"])
LATEST_SCORE_PSI = Gauge("riskstream_drift_latest_score_psi", "Score PSI of the newest evaluated window", ["dataset"])
LAST_RUN = Gauge("riskstream_drift_last_run_timestamp_seconds", "Unix time of the last drift run", ["dataset"])

_ALL = (DRIFTED_SHARE, SCORE_PSI, MAX_PSI, REVIEW_CHANGE, LATEST_SHARE, LATEST_SCORE_PSI, LAST_RUN)


def publish(report: dict[str, Any], dataset: str, now: float | None = None) -> None:
    for g in _ALL:
        g.clear()
    latest = None
    for w in report["windows"]:
        if not w.get("evaluated") or w.get("partial"):
            continue   # a partial window over-represents some weekdays; it is reported but not exported
        key = str(w["start_day"])
        DRIFTED_SHARE.labels(dataset, key).set(w["drifted_share"] or 0.0)
        if w["score"]["psi"] is not None:
            SCORE_PSI.labels(dataset, key).set(w["score"]["psi"])
        if w["max_psi"] is not None:
            MAX_PSI.labels(dataset, key).set(w["max_psi"])
        REVIEW_CHANGE.labels(dataset, key).set(w["decision_mix"]["REVIEW"]["change"])
        latest = w
    if latest is not None:
        LATEST_SHARE.labels(dataset).set(latest["drifted_share"] or 0.0)
        if latest["score"]["psi"] is not None:
            LATEST_SCORE_PSI.labels(dataset).set(latest["score"]["psi"])
    LAST_RUN.labels(dataset).set(time.time() if now is None else now)
