"""Monitoring from immutable decisions and released observations only."""

from datetime import timedelta
from typing import Literal

import polars as pl
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from riskstream.api.errors import AppError
from riskstream.labels.process import LabelConfig
from riskstream.models.evaluation import CostMatrix
from riskstream.monitoring import drift, performance
from riskstream.monitoring.performance_sources import ieee_event_time
from riskstream.storage.database import utc
from riskstream.storage.models import IEEEClockRow, IEEEOutcomeRow, IEEEReplayRow


def distribution(session: Session, frame: pl.DataFrame, *, all_features=False) -> dict:
    # Fixed, disjoint endpoints of the ordered replay. Bound feature memory for long scenarios.
    size = drift.MIN_WINDOW_ROWS
    if len(frame) < 2 * size:
        return {"evaluated": False, "required": 2 * size, "available": len(frame),
                "reason": "Two non-overlapping windows required"}
    selected = pl.concat([frame.head(size), frame.tail(size)])
    ids = selected["score_id"].to_list()
    vectors = dict(session.execute(select(IEEEReplayRow.id, IEEEReplayRow.features)
                                   .where(IEEEReplayRow.id.in_(ids))).all())
    if len(vectors) != len(ids) or not vectors[ids[0]]:
        raise AppError(409, "features_missing", "Verified feature history is incomplete")
    names = sorted(vectors[ids[0]])
    if any(v.keys() != vectors[ids[0]].keys() for v in vectors.values()):
        raise AppError(409, "feature_conflict", "Stored feature contracts differ")
    features = pl.DataFrame([vectors[i] for i in ids], schema={k: pl.Float64 for k in names})

    def window(start):
        part = selected.slice(start, size)
        return {"features": features.slice(start, size), "probability": part["probability"].to_numpy(),
                "decision": part["decision"].to_numpy()}

    return drift.window_report(window(0), window(size), names, top=len(names) if all_features else 15) | {
        "reference_rows": size, "reference_end": selected["transaction_id"][size - 1],
        "current_start": selected["transaction_id"][size]}


def public_metrics(section: dict) -> dict:
    return {k: v for k, v in section.items() if k not in {"oracle", "bias", "calibration"}} | {
        "calibration": section["calibration"]["observed"]}


def report(session: Session, scenario: str, model_version: str | None, policy_version: str | None,
           transaction_id: str | None, role: str, *, view: Literal["full", "performance", "drift"] = "full") -> dict:
    clock = session.get(IEEEClockRow, scenario)
    if clock is None:
        raise AppError(404, "clock_not_found", "Start the scenario clock before monitoring")
    if not clock.score_ids:
        raise AppError(409, "membership_missing", "Repeat the clock request to verify existing payments")
    epoch, now = utc(clock.epoch), utc(clock.as_of)
    score, label = IEEEReplayRow, IEEEOutcomeRow
    query = (select(score.id, score.transaction_id, score.event_time_s, score.amount, score.result, score.review_limit,
                    label.is_fraud, label.label_time)
             .outerjoin(label, and_(label.score_id == score.id, label.label_time <= now))
             .where(score.scenario_id == scenario, score.id.in_(clock.score_ids)))
    rows = {r.id: r for r in session.execute(query)}
    if len(rows) != clock.scored_count:
        raise AppError(409, "incomplete_cohort", "Verified scoring history is incomplete")
    groups = {}
    for key in clock.score_ids:
        row = rows[key]
        result = row.result
        if result.get("role", "champion") != role:
            continue
        model, policy = result["model_version"], result["policy_version"]
        if model_version is not None and model != model_version:
            continue
        if policy_version is not None and policy != policy_version:
            continue
        groups.setdefault((model, policy, result["feature_version"]), []).append(row)
    if transaction_id is not None:
        groups = {k: v for k, v in groups.items() if any(r.transaction_id == transaction_id for r in v)}
    if not groups:
        raise AppError(404, "cohort_not_found", "No matching monitored payments")
    if len(groups) != 1:
        raise AppError(409, "mixed_cohort", "Select a payment or filter by model and policy version")
    (model, policy, feature), records = next(iter(groups.items()))
    frame = pl.DataFrame({
        "score_id": [r.id for r in records], "transaction_id": [r.transaction_id for r in records],
        "event_time_s": [r.event_time_s for r in records], "amount": [float(r.amount) for r in records],
        "decision": [r.result["decision"] for r in records],
        "probability": [r.result["fraud_probability"] for r in records],
        "label_is_fraud": [r.is_fraud for r in records], "label_time": [utc(r.label_time) for r in records],
    }, schema_overrides={"label_time": pl.Datetime("us", "UTC"), "label_is_fraud": pl.Boolean,
                         "probability": pl.Float64}).with_columns(
        ieee_event_time(pl.col("event_time_s"), epoch), pl.lit(None, dtype=pl.Boolean).alias("is_fraud"))
    if frame["event_time"].max() > now:
        raise AppError(409, "future_payment", "Cohort extends beyond the simulation clock")
    if view == "drift":
        shifts = distribution(session, frame, all_features=True)
        return dict(scenario_id=scenario, role=role, model_version=model, policy_version=policy,
                    feature_version=feature, split=clock.split, as_of=now, payments=len(records),
                    scenario_count=clock.scored_count, window=drift.MIN_WINDOW_ROWS,
                    moderate=drift.PSI_MODERATE, drifted=drift.PSI_DRIFTED, drift=shifts,
                    retraining=investigation(shifts))
    maturity = timedelta(hours=LabelConfig.load("ieee_cis").chargeback.max_hours)
    limits = {r.review_limit for r in records}
    limit = limits.pop() if len(limits) == 1 else None
    stats = performance.weekly_report(frame, epoch=epoch, as_of=now, maturity=maturity,
                                      cost_matrix=CostMatrix.from_config(dataset="ieee_cis"), review_limit=limit)
    mature = frame.filter(pl.col("event_time") + maturity <= now)
    observed = frame["label_time"].count()
    result = {
        "scenario_id": scenario, "role": role, "model_version": model, "policy_version": policy,
        "feature_version": feature, "split": clock.split, "as_of": now,
        "maturity_hours": stats["meta"]["maturity_hours"], "weekly_minimum": stats["meta"]["min_matured"],
        "labels": {"released": observed, "unobserved": len(frame) - observed, "coverage": observed / len(frame)},
        "overall": public_metrics(stats["overall"]) | {
            "confirmed_legitimate_reviews": mature.filter(
                (pl.col("decision") == "REVIEW") & ~pl.col("label_is_fraud")).height,
            "known_approved_fraud": mature.filter((pl.col("decision") == "APPROVE") & pl.col("label_is_fraud")).height,
        },
        "weeks": [public_metrics(w) for w in stats["weeks"]],
    }
    if view == "performance":
        by_decision = {}
        for decision in ("APPROVE", "REVIEW", "DECLINE"):
            group = mature.filter(pl.col("decision") == decision)
            by_decision[decision] = dict(
                matured=len(group), fraud=int(group["label_is_fraud"].sum()),
                legitimate=int((~group["label_is_fraud"]).sum()),
                unknown=group["label_is_fraud"].null_count(),
            )
        return result | {"scenario_count": clock.scored_count, "by_decision": by_decision}
    shifts = distribution(session, frame)
    return result | {"drift": shifts, "retraining": investigation(shifts)}


def investigation(shifts):
    signal = None
    if shifts["evaluated"]:
        signal = shifts["score"]["status"] == "drifted" or shifts["features_drifted"] > 0
    return {"mode": "offline", "investigate_drift": signal}
