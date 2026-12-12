"""Read-only validation replay. Run from repository root with the local venv."""

import json
from collections import Counter
from pathlib import Path
from time import perf_counter_ns

import numpy as np
import polars as pl

from riskstream.config import Settings
from riskstream.features import ieee_cis as ieee
from riskstream.features.registry import get_registry
from riskstream.inference.runtimes import load_runtimes
from riskstream.monitoring.resources import peak_rss_mb

VERSION = "20261124083727-ieee_cis-lightgbm_no_behavior"
POLICY = Path("models/policies") / VERSION / "policy-ieee-1.1.0-20261206070229.json"


def main():
    directory = ieee.features_dir()
    settings = Settings(ieee_model_bundle_path=str(Path("models/candidates") / VERSION),
                        ieee_features_path=str(directory), ieee_policy_path=str(POLICY))
    runtimes = load_runtimes(settings, get_registry(), require_approved=False)
    runtime = runtimes["ieee_cis"]
    model, pipeline = runtime.model, runtime.ieee_features
    assert model and pipeline, runtime.error
    names = model.feature_names
    assert list(pipeline.names) == names and len(names) == 407
    print("runtime peak MB", peak_rss_mb())
    raw = pl.scan_parquet(directory.parent.parent / "splits/val.parquet")
    offline = pl.scan_parquet(directory / "val.parquet")
    count = raw.select(pl.len()).collect().item()
    assert count == offline.select(pl.len()).collect().item()
    timings = np.empty(count)
    decisions = Counter()
    max_bytes = 0
    largest_delta = 0.0
    single = Counter()
    for start in range(0, count, 4096):
        rows = raw.slice(start, 4096).select("transaction_id", *pipeline.input_names).collect()
        reference = offline.slice(start, 4096).select("transaction_id", *names).collect()
        assert rows["transaction_id"].equals(reference["transaction_id"])
        expected = reference.select(names).to_numpy().astype(np.float32)
        actual = np.empty_like(expected)
        baseline = model.bundle.predict_proba(expected)
        for i, event in enumerate(rows.iter_rows(named=True)):
            payload = json.dumps(event, allow_nan=False, separators=(",", ":"))
            max_bytes = max(max_bytes, len(payload.encode()))
            fields = json.loads(payload)
            fields.pop("transaction_id")
            before = perf_counter_ns()
            features = pipeline.transform(fields)
            timings[start + i] = (perf_counter_ns() - before) / 1e6
            actual[i] = list(features.values())
            decision = model.policy.decide(baseline[i]).decision
            decisions[decision] += 1
            if single[decision] < 10:
                score, result = model.score_one(features)
                np.testing.assert_allclose(score, baseline[i], atol=1e-12, rtol=0)
                assert result.decision == decision
                single[decision] += 1
        np.testing.assert_array_equal(actual, expected)
        scores = model.bundle.predict_proba(actual)
        np.testing.assert_allclose(scores, baseline, atol=1e-12, rtol=0)
        largest_delta = max(largest_delta, float(abs(scores - baseline).max()))
        assert all(model.policy.decide(a) == model.policy.decide(b)
                   for a, b in zip(scores, baseline, strict=True))
    assert len(single) == 3
    print(count, "rows", count * len(names), "features, max probability delta", largest_delta)
    print(decisions, "single calls", single, "max bytes", max_bytes)
    print("transform ms p50/p95/p99", np.percentile(timings, [50, 95, 99]), "audit peak MB", peak_rss_mb())


if __name__ == "__main__":
    main()
