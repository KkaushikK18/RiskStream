"""Inputs for the performance report: scored payments with their decisions, truth and labels.

* ``ieee_cis_frame``: offline. Scores the IEEE-CIS splits with a saved bundle, decides with the policy file's
  thresholds, and plans labels with the simulated label process. Splits are scored one at a time to keep memory low.
* ``live_frame``: the deployed system. Champion predictions joined to the labels that were actually delivered
  through ``POST /v1/labels``; ``label_time`` is what the labeler supplied, ``available_at`` is not read.

Both return the frame ``monitoring.performance.weekly_report`` expects.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
from sqlalchemy import select
from sqlalchemy.orm import Session

from riskstream.config import PROJECT_ROOT, thresholds_config
from riskstream.inference.decision_policy import DecisionPolicy
from riskstream.labels.process import LabelConfig, plan_labels
from riskstream.logging_config import get_logger
from riskstream.models.evaluation import DecisionThresholds
from riskstream.storage.database import utc
from riskstream.storage.models import LabelRow, PredictionRow, TransactionRow

logger = get_logger(__name__)

IEEE_DAY0_SECONDS = 86_400        # TransactionDT of the first possible payment; day 0 of the dataset
DECISION_NAMES = np.array(["APPROVE", "REVIEW", "DECLINE"])
_TS = pl.Datetime("us", "UTC")


def default_bundle(dataset: str) -> Path:
    """Newest candidate bundle for the dataset, as ``tune-policy`` chooses it."""
    found = sorted((PROJECT_ROOT / "models" / "candidates").glob(f"*-{dataset}-*"))
    if not found:
        raise FileNotFoundError(f"No candidate bundle for {dataset}; run `train` first")
    return found[-1]


def default_policy(bundle_dir: Path, dataset: str, policies_root: Path | None = None) -> Path:
    """Newest policy file of the dataset's configured policy version, tuned for this bundle."""
    root = policies_root if policies_root is not None else PROJECT_ROOT / "models" / "policies"
    version = str(thresholds_config(dataset)["policy_version"])
    found = sorted((root / Path(bundle_dir).name).glob(f"policy-{version}-*.json"))
    if not found:
        raise FileNotFoundError(f"No policy-{version}-*.json for {Path(bundle_dir).name} under {root}; run `tune-policy`")
    return found[-1]


def decide_all(p: np.ndarray, policy: DecisionPolicy) -> np.ndarray:
    """Vectorised ``DecisionPolicy.decide``: decision names for an array of probabilities."""
    codes = DecisionThresholds(review=policy.review_threshold, decline=policy.decline_threshold).decide(p)
    return DECISION_NAMES[codes]


def ieee_event_time(event_time_s: pl.Expr, epoch: datetime) -> pl.Expr:
    """Simulated event time: ``epoch + (TransactionDT - 86400) s``, so day 0 of the dataset starts at the epoch."""
    return (pl.lit(epoch).dt.cast_time_unit("us") + pl.duration(
        seconds=event_time_s.cast(pl.Int64) - IEEE_DAY0_SECONDS)).cast(_TS).alias("event_time")


def ieee_cis_frame(bundle_dir: Path, policy_path: Path, splits: list[str], epoch: datetime,
                   dataset: str = "ieee_cis") -> tuple[pl.DataFrame, dict[str, Any]]:
    """Score ``splits`` in time order and return the report frame plus run metadata."""
    from riskstream.features.offline import load_features, registry_for
    from riskstream.models.artifacts import load_bundle
    from riskstream.monitoring.resources import peak_rss_mb

    registry = registry_for(dataset)
    bundle = load_bundle(bundle_dir)
    bundle = load_bundle(bundle_dir, registry.schema_hash(bundle.metadata.get("feature_set", "full")))
    policy = DecisionPolicy.load(policy_path)
    parts = []
    for split in splits:
        df = load_features(dataset, split)
        p = bundle.predict_proba(df.select(bundle.feature_names).to_numpy().astype(np.float32, copy=False))
        parts.append(pl.DataFrame({
            "transaction_id": df["transaction_id"], "event_time_s": df["event_time_s"], "amount": df["amount"].cast(pl.Float64),
            "is_fraud": df["is_fraud"].cast(pl.Boolean), "probability": p.astype(np.float64),
            "decision": decide_all(p, policy), "period": [split] * len(df)}))
        del df
        logger.info("scored %s: %d payments, peak RSS %s MB", split, len(parts[-1]), peak_rss_mb())
    pay = pl.concat(parts).with_columns(ieee_event_time(pl.col("event_time_s"), epoch)).drop("event_time_s")
    pay = pay.sort("event_time")
    plan = plan_labels(pay.select("transaction_id", "event_time", "decision", "is_fraud"), LabelConfig.load(dataset))
    frame = pay.join(plan.select("transaction_id", "label_is_fraud", "label_time"), on="transaction_id", how="left")
    meta = {"model_version": bundle.model_version, "policy_version": policy.policy_version,
            "review_limit": policy.review_queue_limit, "approval_status": policy.approval_status,
            "bundle": str(bundle_dir), "policy": str(policy_path), "splits": list(splits),
            "peak_rss_mb": peak_rss_mb()}
    return frame.select("transaction_id", "event_time", "decision", "probability", "amount", "is_fraud",
                        "label_is_fraud", "label_time", "period"), meta


def live_frame(session: Session, truth: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    """Champion predictions of API-scored payments with the labels delivered so far.

    Returns the frame and the number of payments without ground truth (kept with a null ``is_fraud``).
    """
    stmt = (select(TransactionRow.transaction_id, TransactionRow.event_time, PredictionRow.decision,
                   PredictionRow.fraud_probability, TransactionRow.amount, LabelRow.is_fraud, LabelRow.label_time)
            .join(PredictionRow, PredictionRow.transaction_id == TransactionRow.transaction_id)
            .outerjoin(LabelRow, LabelRow.transaction_id == TransactionRow.transaction_id)
            .where(PredictionRow.role.in_(("champion", "canary"))).order_by(TransactionRow.step, TransactionRow.id))
    rows = session.execute(stmt).all()
    scored = pl.DataFrame({
        "transaction_id": [r[0] for r in rows], "event_time": [utc(r[1]) for r in rows],
        "decision": [r[2] for r in rows], "probability": [float(r[3]) for r in rows],
        "amount": [float(r[4]) for r in rows], "label_is_fraud": [r[5] for r in rows],
        "label_time": [None if r[6] is None else utc(r[6]) for r in rows],
    }, schema={"transaction_id": pl.String, "event_time": _TS, "decision": pl.String, "probability": pl.Float64,
               "amount": pl.Float64, "label_is_fraud": pl.Boolean, "label_time": _TS})
    joined = scored.join(truth.select("transaction_id", "is_fraud"), on="transaction_id", how="left")
    no_truth = int(joined["is_fraud"].is_null().sum())
    frame = joined.with_columns(pl.lit("live").alias("period")).select(
        "transaction_id", "event_time", "decision", "probability", "amount", "is_fraud", "label_is_fraud",
        "label_time", "period")
    return frame, no_truth

