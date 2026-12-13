"""Evidence for a committed IEEE payment and its accepted redeliveries."""

from datetime import UTC, datetime
from typing import Literal

from fastapi import Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from riskstream.api.errors import AppError
from riskstream.api.schemas.scoring import IEEEReplayRequest, IEEEReplayResponse
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import (
    AuditEventRow,
    IEEEClockRow,
    IEEEOutcomeRow,
    IEEEReplayRow,
    OutboxEventRow,
)
from riskstream.storage.repositories import ieee_replay
from riskstream.storage.repositories.events import add_audit_event

TRACE = "ieee.score.trace.v1"
RETRY = "ieee.score.retry.v1"


class Delivery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    event_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    generated_at_ms: int | None = Field(None, ge=0, le=4102444800000)
    received_at: AwareDatetime
    topic: str = Field(pattern=r"^[a-zA-Z0-9._-]{1,249}$")
    partition: int = Field(ge=0)
    offset: int = Field(ge=0)


class Stage(BaseModel):
    stage_id: str
    service: str
    at: AwareDatetime | None = None
    duration_ms: float | None = None
    status: Literal["completed", "reported", "pending", "retry_pending", "unknown"] = "completed"
    details: dict = Field(default_factory=dict)


class Timeline(BaseModel):
    trace_id: str
    scenario_id: str
    transaction_id: str
    event_time_s: int
    amount: float
    prediction: IEEEReplayResponse
    origin: Literal["worker_reported", "http", "legacy"]
    stages: list[Stage]
    retries: list[list[Stage]]
    simulation_time: AwareDatetime | None = None


class Trace:
    def __init__(self, request: Request, payment: IEEEReplayRequest, actor: str):
        self.key = ieee_replay.event_key(payment.scenario_id, payment.transaction_id)
        self.actor = actor
        self.attempt_id = None
        self.stages = []
        raw = request.headers.get("X-IEEE-Delivery")
        self.origin = "http" if raw is None else "worker_reported"
        if raw is not None:
            try:
                delivery = Delivery.model_validate_json(raw)
            except ValidationError as exc:
                raise AppError(422, "validation_error", "Invalid delivery metadata") from exc
            self.attempt_id = delivery.event_id
            if delivery.generated_at_ms is not None:
                generated = datetime.fromtimestamp(delivery.generated_at_ms / 1000, UTC)
                self.stages.append(Stage(stage_id="generated", service="replay", at=generated, status="reported"))
            # A consumed offset implies publication but supplies no producer acknowledgement time.
            self.stages.extend([
                Stage(stage_id="ingested", service="redpanda", status="reported",
                      details=delivery.model_dump(include={"topic", "partition", "offset", "event_id"})),
                Stage(stage_id="received", service="scoring-worker", status="reported",
                      at=delivery.received_at.astimezone(UTC)),
            ])
        self.mark("request_validated", field_count=len(payment.fields))

    def mark(self, name: str, seconds: float | None = None, **details):
        self.stages.append(Stage(stage_id=name, service="scoring-api", at=utcnow(), details=details,
                                 duration_ms=None if seconds is None else round(seconds * 1000, 4)))

    def save(self, session: Session, retry: bool = False, *, evidence: dict | None = None):
        if retry:
            self.mark("original_returned")
        details = {"origin": self.origin, "stages": [s.model_dump(mode="json") for s in self.stages]}
        if evidence:
            details["explanation"] = evidence
        add_audit_event(session, RETRY if retry else TRACE, self.actor, self.key, details)


def timeline(session: Session, row: IEEEReplayRow, *, retry_limit: int | None = None) -> Timeline:
    key = ieee_replay.event_key(row.scenario_id, row.transaction_id)
    origin, stages, retries = "legacy", [], []
    events = select(AuditEventRow).where(
        AuditEventRow.subject == key, AuditEventRow.event_type.in_([TRACE, RETRY])
    ).order_by(AuditEventRow.id)
    if retry_limit is not None:
        latest = select(AuditEventRow.id).where(
            AuditEventRow.subject == key, AuditEventRow.event_type == RETRY
        ).order_by(AuditEventRow.id.desc()).limit(retry_limit)
        events = events.where((AuditEventRow.event_type == TRACE) | AuditEventRow.id.in_(latest))
    for audit in session.scalars(events):
        if audit.event_type == TRACE:
            origin, stages = audit.details["origin"], audit.details["stages"]
        else:
            retries.append(audit.details["stages"])

    stages.append(Stage(stage_id="committed", service="database"))
    event = session.scalar(select(OutboxEventRow).filter_by(event_key=key, topic=ieee_replay.TOPIC_IEEE_SCORED))
    publication = Stage(stage_id="outbox_published", service="outbox-relay", status="unknown")
    if event is not None:
        publication.details = dict(event_id=event.event_id, topic=event.topic, attempts=event.attempts)
        publication.at = utc(event.published_at)
        publication.status = "completed" if publication.at else ("retry_pending" if event.attempts else "pending")
    stages.append(publication)
    clock = session.get(IEEEClockRow, row.scenario_id)
    now = utc(clock.as_of) if clock else None
    if now:
        label = session.get(IEEEOutcomeRow, row.id)
        if label and utc(label.label_time) <= now:
            stages.append(Stage(stage_id="outcome_received", service="label-simulator", at=utc(label.available_at),
                                details={"is_fraud": label.is_fraud, "source": label.source,
                                         "label_time": utc(label.label_time).isoformat(), "simulated": True}))
    return Timeline(simulation_time=now, trace_id=key, scenario_id=row.scenario_id, transaction_id=row.transaction_id,
                    event_time_s=row.event_time_s, amount=float(row.amount), prediction=row.result,
                    origin=origin, stages=stages, retries=retries)
