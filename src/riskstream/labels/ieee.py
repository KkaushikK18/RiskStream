"""Scenario clock. Only released observations cross the simulation boundary."""

from datetime import datetime, timedelta
from typing import Literal

import polars as pl
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from riskstream.api.errors import AppError
from riskstream.data.ieee_cis import load_split
from riskstream.labels.process import LabelConfig, due_by, plan_labels
from riskstream.monitoring.performance_sources import ieee_event_time
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import IEEEClockRow, IEEEOutcomeRow, IEEEReplayRow
from riskstream.storage.repositories.events import add_audit_event
from riskstream.storage.repositories.ieee_replay import fingerprint


class Advance(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    split: Literal["val", "test"]
    offset: int = Field(0, ge=0, le=1_000_000)
    count: int = Field(ge=1, le=10_000)
    elapsed_s: int = Field(0, ge=0, le=365 * 86400)


class Clock(BaseModel):
    scenario_id: str
    split: str
    offset: int
    count: int
    as_of: datetime
    observed: int


def snapshot(session: Session, row: IEEEClockRow) -> Clock:
    from sqlalchemy import func

    observed = session.scalar(select(func.count()).select_from(IEEEOutcomeRow).join(IEEEReplayRow).where(
        IEEEReplayRow.scenario_id == row.scenario_id, IEEEOutcomeRow.label_time <= row.as_of))
    return Clock(scenario_id=row.scenario_id, split=row.split, offset=row.start_offset,
                 count=row.scored_count, as_of=utc(row.as_of), observed=observed)


def advance(session: Session, scenario: str, batch: Advance, actor: str, epoch: datetime, inputs, *, reason=None) -> Clock:
    try:
        source = (load_split(batch.split).select("transaction_id", "is_fraud", *inputs)
                  .slice(batch.offset, batch.count).collect())
    except (FileNotFoundError, pl.exceptions.PolarsError) as exc:
        raise AppError(503, "simulation_unavailable", "Canonical replay split unavailable") from exc
    if source.height != batch.count:
        raise AppError(422, "invalid_batch", "Requested range exceeds split")

    score = IEEEReplayRow
    rows = session.execute(select(score.id, score.transaction_id, score.request_sha256,
                                  score.result["decision"].as_string().label("decision"))
                           .where(score.scenario_id == scenario, score.transaction_id.in_(source["transaction_id"].to_list())))
    index = {r.transaction_id: r for r in rows}
    decisions = []
    for fields in source.select("transaction_id", *inputs).iter_rows(named=True):
        tid = fields.pop("transaction_id")
        record = index.get(tid)
        if record is None or record.request_sha256 != fingerprint(fields):
            raise AppError(409, "batch_incomplete", "All canonical payments must be scored before advancing")
        decisions.append(record.decision)

    payments = source.select("transaction_id", "is_fraud", ieee_event_time(pl.col("event_time_s"), epoch))
    target = payments["event_time"].max() + timedelta(seconds=batch.elapsed_s)
    plan = plan_labels(payments.with_columns(pl.Series("decision", decisions)), LabelConfig.load("ieee_cis"))
    due = due_by(plan, target)

    # Serialize competing advances, including two simultaneous first requests.
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    session.execute(insert(IEEEClockRow).values(
        scenario_id=scenario, split=batch.split, start_offset=batch.offset, scored_count=0,
        epoch=epoch, as_of=target).on_conflict_do_nothing(index_elements=["scenario_id"]))
    clock = session.get(IEEEClockRow, scenario, with_for_update=True)
    if (clock.split, clock.start_offset, utc(clock.epoch)) != (batch.split, batch.offset, epoch):
        raise AppError(409, "scenario_conflict", "Scenario split, offset and epoch are fixed")
    if target < utc(clock.as_of) or batch.count < clock.scored_count:
        raise AppError(409, "clock_regression", "Scenario time and scored range cannot move backwards")
    ids = [index[tid].id for tid in source["transaction_id"]]
    if clock.score_ids is not None and ids[:clock.scored_count] != clock.score_ids:
        raise AppError(409, "scenario_conflict", "Previously verified payment range changed")
    clock.score_ids = ids
    if target == utc(clock.as_of) and batch.count == clock.scored_count:
        return snapshot(session, clock)

    clock.as_of, clock.scored_count = target, batch.count
    existing = set(session.scalars(select(IEEEOutcomeRow.score_id).join(score).where(score.scenario_id == scenario)))
    from riskstream.console.journal import emit
    from riskstream.storage.models import ConsoleJob

    job = session.get(ConsoleJob, scenario, with_for_update=True) if scenario.startswith("cs_") else None
    received = utcnow()
    for item in due.iter_rows(named=True):
        score_id = index[item["transaction_id"]].id
        if score_id not in existing:
            if job:
                emit(session, job, "outcome_received", item["transaction_id"], details={
                    "source": item["source"], "is_fraud": item["label_is_fraud"],
                    "label_time": item["label_time"].isoformat(), "simulated": True})
            session.add(IEEEOutcomeRow(score_id=score_id, is_fraud=item["label_is_fraud"], source=item["source"],
                                       label_time=item["label_time"], available_at=received))
    session.flush()
    result = snapshot(session, clock)
    if job:
        emit(session, job, "clock_advanced", details=result.model_dump(mode="json"))
    audit = result.model_dump(mode="json")
    if reason is not None:
        audit.update(reason=reason, elapsed_s=batch.elapsed_s)
    add_audit_event(session, "ieee.clock.advanced", actor, scenario, audit)
    return result
