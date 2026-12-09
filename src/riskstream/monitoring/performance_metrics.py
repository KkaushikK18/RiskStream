"""Gauges for the performance report, served by ``monitor-performance --metrics-port``.

The report is an offline batch result, so these gauges describe the last run, not live traffic. Week labels are ISO
dates (about 27 on IEEE-CIS), so cardinality is bounded. ``publish`` clears every gauge first, so a smaller report
leaves no stale weeks behind.
"""

from __future__ import annotations

import time
from typing import Any

from prometheus_client import Gauge

_WEEK = ["dataset", "week_start"]
_VIEW = [*_WEEK, "view"]

PRECISION = Gauge("riskstream_perf_precision", "REVIEW precision on matured payments", _VIEW)
RECALL = Gauge("riskstream_perf_recall",
               "Recall on matured payments (observed: REVIEW among APPROVE+REVIEW fraud; oracle: REVIEW+DECLINE "
               "among all fraud)", _VIEW)
COST = Gauge("riskstream_perf_cost_per_payment", "Expected cost per matured payment (observed view omits "
             "false-decline cost)", _VIEW)
CALIBRATION_GAP = Gauge("riskstream_perf_calibration_gap", "Mean predicted probability minus observed fraud rate",
                        _VIEW)
REVIEW_SHARE = Gauge("riskstream_perf_review_share", "Share of the week's payments sent to REVIEW", _WEEK)
MATURED = Gauge("riskstream_perf_matured_payments", "Matured payments in the week", _WEEK)
REVIEW_LIMIT = Gauge("riskstream_perf_review_queue_limit", "Review queue limit used for the report", ["dataset"])
LAST_RUN = Gauge("riskstream_perf_last_run_timestamp_seconds", "Unix time of the last performance run", ["dataset"])

_ALL = (PRECISION, RECALL, COST, CALIBRATION_GAP, REVIEW_SHARE, MATURED, REVIEW_LIMIT, LAST_RUN)


def _set(gauge: Gauge, value: float | None, *labels: str) -> None:
    if value is not None:
        gauge.labels(*labels).set(value)


def publish(report: dict[str, Any], dataset: str, now: float | None = None) -> None:
    for g in _ALL:
        g.clear()
    for w in report["weeks"]:
        wk = w["week_start"]
        _set(REVIEW_SHARE, w["review_share"], dataset, wk)
        _set(MATURED, float(w["matured"]), dataset, wk)
        for view in ("observed", "oracle"):
            v = w[view]
            _set(PRECISION, v["precision"], dataset, wk, view)
            _set(RECALL, v["recall_flagged"] if view == "oracle" else v["recall"], dataset, wk, view)
            _set(COST, v["cost_per_payment"], dataset, wk, view)
            _set(CALIBRATION_GAP, w["calibration"][view]["gap"], dataset, wk, view)
    _set(REVIEW_LIMIT, report["meta"]["review_limit"], dataset)
    LAST_RUN.labels(dataset).set(time.time() if now is None else now)
