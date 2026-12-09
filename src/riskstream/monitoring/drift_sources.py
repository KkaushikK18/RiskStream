"""Inputs for the drift report on IEEE-CIS (offline, time-ordered).

* **Feature reference**: a seeded random sample of the *training* split, the data the model learned from.
* **Score reference**: the model's scores on a *baseline window* (the first ``baseline_days`` of the current splits),
  not on training data. A model scores data it was fitted on differently from new data, so training scores would
  flag every clean window. Windows after the baseline are compared with it.
* **Windows**: consecutive ``window_days`` blocks of the current splits, by simulated day
  (``(TransactionDT - 86400) // 86400``, day 0 = first possible payment).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from riskstream.inference.decision_policy import DecisionPolicy
from riskstream.logging_config import get_logger
from riskstream.monitoring.performance_sources import IEEE_DAY0_SECONDS, decide_all

logger = get_logger(__name__)

REF_SAMPLE_ROWS = 50_000
REF_SEED = 20260101


def _load(dataset: str, split: str, columns: list[str]) -> pl.DataFrame:
    from riskstream.features.offline import features_dir

    path = features_dir(dataset) / f"{split}.parquet"
    if not path.exists():
        raise FileNotFoundError(f"{path} not found. Run: python -m riskstream.cli build-features")
    return pl.scan_parquet(path).select(columns).collect()


def day_of(event_time_s: pl.Expr) -> pl.Expr:
    return ((event_time_s.cast(pl.Int64) - IEEE_DAY0_SECONDS) // 86_400).alias("day")


def _block(df: pl.DataFrame, features: list[str], bundle: Any, policy: DecisionPolicy) -> dict[str, Any]:
    p = bundle.predict_proba(df.select(features).to_numpy().astype(np.float32, copy=False)).astype(np.float64)
    return {"features": df.select(features), "probability": p, "decision": decide_all(p, policy),
            "is_fraud": df["is_fraud"].cast(pl.Boolean).to_numpy()}


def _slice(block: dict[str, Any], mask: np.ndarray) -> dict[str, Any]:
    return {"features": block["features"].filter(pl.Series(mask)), "probability": block["probability"][mask],
            "decision": block["decision"][mask], "is_fraud": block["is_fraud"][mask]}


def ieee_cis_windows(bundle_dir: Path, policy_path: Path, current_splits: list[str], *, window_days: int = 7,
                     baseline_days: int = 14, dataset: str = "ieee_cis",
                     ref_rows: int = REF_SAMPLE_ROWS) -> dict[str, Any]:
    """Reference blocks and the list of current windows, each ``{label, days, block}``."""
    from riskstream.features.offline import registry_for
    from riskstream.models.artifacts import load_bundle
    from riskstream.monitoring.resources import peak_rss_mb

    registry = registry_for(dataset)
    bundle = load_bundle(bundle_dir)
    bundle = load_bundle(bundle_dir, registry.schema_hash(bundle.metadata.get("feature_set", "full")))
    policy = DecisionPolicy.load(policy_path)
    feats = list(bundle.feature_names)
    cols = [*feats, "event_time_s", "is_fraud"]

    train = _load(dataset, "train", cols)
    train = train.sample(n=min(ref_rows, len(train)), seed=REF_SEED)
    feature_ref = {"features": train.select(feats), "is_fraud": train["is_fraud"].cast(pl.Boolean).to_numpy()}
    del train
    logger.info("reference sample %d rows, peak RSS %s MB", len(feature_ref["features"]), peak_rss_mb())

    cur = pl.concat([_load(dataset, s, cols) for s in current_splits]).sort("event_time_s")
    days = cur.select(day_of(pl.col("event_time_s")))["day"].to_numpy()
    block = _block(cur, feats, bundle, policy)
    del cur
    first = int(days.min())
    base_mask = days < first + baseline_days
    baseline = _slice(block, base_mask)
    ref = {"features": feature_ref["features"], "probability": baseline["probability"],
           "decision": baseline["decision"], "is_fraud": feature_ref["is_fraud"]}
    windows = []
    start = first + baseline_days
    last = int(days.max())
    while start <= last:
        m = (days >= start) & (days < start + window_days)
        covered = len(np.unique(days[m]))
        # A window with fewer than window_days of data (the end of the dataset) over-represents some weekdays.
        windows.append({"label": f"days {start}-{start + window_days - 1}", "start_day": start,
                        "partial": covered < window_days, "block": _slice(block, m)})
        start += window_days
    meta = {"model_version": bundle.model_version, "policy_version": policy.policy_version,
            "reference_rows": len(feature_ref["features"]), "baseline_rows": int(base_mask.sum()),
            "baseline_days": [first, first + baseline_days - 1], "window_days": window_days,
            "current_splits": list(current_splits), "n_features": len(feats),
            "peak_rss_mb": peak_rss_mb()}
    return {"ref": ref, "baseline": baseline, "windows": windows, "features": feats, "meta": meta}
