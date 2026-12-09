"""Performance report inputs: IEEE-CIS time mapping, decision vectorisation, default files, CLI parser."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import numpy as np
import polars as pl
import pytest

from riskstream.cli import build_parser
from riskstream.inference.decision_policy import DecisionPolicy
from riskstream.monitoring.performance_sources import decide_all, default_policy, ieee_event_time

EPOCH = datetime(2026, 1, 1, tzinfo=UTC)


def test_ieee_time_mapping_puts_day_0_at_the_epoch():
    df = pl.DataFrame({"event_time_s": [86_400, 86_400 + 3_600, 86_400 + 181 * 86_400 + 5]})
    out = df.select(ieee_event_time(pl.col("event_time_s"), EPOCH))["event_time"]
    assert out.dtype == pl.Datetime("us", "UTC")
    assert out.to_list() == [EPOCH, EPOCH + timedelta(hours=1), EPOCH + timedelta(days=181, seconds=5)]


def test_vectorised_decisions_equal_the_policy_decide(tmp_path):
    path = tmp_path / "policy.json"
    path.write_text(json.dumps({"policy_version": "t", "model_version": "m",
                                "thresholds": {"review": 0.14721, "decline": 0.43955}}))
    policy = DecisionPolicy.load(path)
    p = np.concatenate([np.random.default_rng(0).random(2000), [0.0, 1.0, 0.14721, 0.43955, 0.1472099, 0.4395499]])
    assert decide_all(p, policy).tolist() == [policy.decide(float(x)).decision for x in p]


def test_default_policy_is_the_newest_file_of_the_configured_version(tmp_path):
    from riskstream.config import thresholds_config
    version = str(thresholds_config("ieee_cis")["policy_version"])
    bundle = tmp_path / "bundles" / "20260101-ieee_cis-m"
    d = tmp_path / "policies" / bundle.name
    d.mkdir(parents=True)
    for name in (f"policy-{version}-20260101000000.json", f"policy-{version}-20260301000000.json",
                 "policy-other-20260901000000.json"):
        (d / name).write_text("{}")
    assert default_policy(bundle, "ieee_cis", tmp_path / "policies").name == f"policy-{version}-20260301000000.json"
    with pytest.raises(FileNotFoundError):
        default_policy(tmp_path / "bundles" / "missing", "ieee_cis", tmp_path / "policies")


def test_monitor_performance_parser():
    a = build_parser().parse_args(["monitor-performance", "--dataset", "ieee_cis", "--splits", "val", "test",
                                   "--maturity-hours", "240", "--metrics-port", "9104"])
    assert a.func.__name__ == "cmd_monitor_performance"
    assert (a.splits, a.maturity_hours, a.metrics_port, a.min_matured) == (["val", "test"], 240.0, 9104, 200)
    assert build_parser().parse_args(["monitor-performance"]).dataset == "ieee_cis"
