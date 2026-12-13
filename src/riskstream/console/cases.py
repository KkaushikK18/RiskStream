"""Review queue derived from immutable decisions and independently versioned actions."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, func, select
from sqlalchemy.exc import IntegrityError

from riskstream.api.errors import AppError
from riskstream.console.access import Identity, identity, sessions
from riskstream.console.journal import scoped
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import CaseEvent as Event
from riskstream.storage.models import ConsoleItem as Item
from riskstream.storage.models import IEEEReplayRow as Score

router = APIRouter(prefix="/scenarios/{scenario}/cases")
User = Annotated[Identity, Depends(identity)]


class Action(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0, le=2147483646)
    action: Literal["claim", "release", "note", "resolve", "reopen"]
    note: str = Field(min_length=1, max_length=1000, pattern=r"^[^\x00]+$")
    resolution: Literal["fraud", "legitimate", "inconclusive"] | None = None

    @model_validator(mode="after")
    def check_resolution(self):
        if (self.action == "resolve") != (self.resolution is not None):
            raise ValueError("Provide a finding only when resolving a case")
        return self


def reviews(scenario):
    return select(Score.transaction_id).join(Item, and_(
        Item.scenario_id == Score.scenario_id, Item.transaction_id == Score.transaction_id
    )).where(Score.scenario_id == scenario, Score.result["decision"].as_string() == "REVIEW")


def summary(tid, event):
    assignee = event.assignee if event else None
    finding = event.resolution if event else None
    return dict(transaction_id=tid, revision=event.revision if event else 0, assignee=assignee,
                resolution=finding, status="resolved" if finding else "assigned" if assignee else "open")


@router.get("")
def queue(request: Request, response: Response, scenario: str, user: User,
          offset: int = Query(0, ge=0, le=2147483647),
          status: Literal["all", "open", "assigned", "resolved"] = "all"):
    response.headers["Cache-Control"] = "no-store"
    with sessions(request)() as s:
        scoped(s, scenario, user.owner)
        latest = select(func.max(Event.revision)).where(
            Event.scenario_id == scenario, Event.transaction_id == Score.transaction_id
        ).correlate(Score).scalar_subquery()
        risk = Score.result["fraud_probability"].as_float()
        query = reviews(scenario).add_columns(risk, Event).outerjoin(Event, and_(
            Event.scenario_id == scenario, Event.transaction_id == Score.transaction_id,
            Event.revision == latest))
        if status == "open":
            query = query.where(Event.revision.is_(None) | Event.assignee.is_(None))
        elif status == "assigned":
            query = query.where(Event.assignee.is_not(None), Event.resolution.is_(None))
        elif status == "resolved":
            query = query.where(Event.resolution.is_not(None))
        rows = s.execute(query.order_by(risk.desc(), Score.id).offset(offset).limit(26)).all()
        return dict(items=[summary(tid, e) | dict(risk=p) for tid, p, e in rows[:25]], more=len(rows) > 25)


def history(s, scenario, tid, user):
    scoped(s, scenario, user.owner)
    if not s.scalar(reviews(scenario).where(Score.transaction_id == tid)):
        raise AppError(404, "case_missing", "No committed review for this payment")
    return list(s.scalars(select(Event).filter_by(scenario_id=scenario, transaction_id=tid)
                          .order_by(Event.revision)))


def detail(tid, events):
    return summary(tid, events[-1] if events else None) | dict(history=[
        dict(actor=e.actor, action=e.action, note=e.note, resolution=e.resolution,
             revision=e.revision, recorded_at=utc(e.recorded_at)) for e in events])


@router.get("/{tid}")
def read_case(request: Request, response: Response, scenario: str, tid: str, user: User):
    response.headers["Cache-Control"] = "no-store"
    with sessions(request)() as s:
        return detail(tid, history(s, scenario, tid, user))


def conflict():
    return AppError(409, "case_conflict", "Case changed. Refresh the case before continuing.")


@router.post("/{tid}")
def change(request: Request, response: Response, scenario: str, tid: str, user: User, body: Action):
    response.headers["Cache-Control"] = "no-store"
    if user.viewer or not user.analyst:
        raise AppError(403, "forbidden", "Named analyst access required")
    try:
        with sessions(request).begin() as s:
            events = history(s, scenario, tid, user)
            case = summary(tid, events[-1] if events else None)
            if body.revision != case["revision"]:
                raise conflict()
            allowed = {"open": ("claim",), "assigned": ("note", "resolve", "release"),
                       "resolved": ("reopen",)}
            if body.action not in allowed[case["status"]]:
                raise AppError(409, "invalid_action", "Action unavailable in this case state")
            if case["status"] == "assigned" and case["assignee"] != user.analyst:
                raise AppError(403, "not_assigned", "Only the assigned analyst can update this case")
            event = Event(scenario_id=scenario, transaction_id=tid, revision=body.revision + 1,
                          action=body.action, actor=user.analyst, note=body.note, recorded_at=utcnow(),
                          assignee=None if body.action == "release" else user.analyst,
                          resolution=body.resolution)
            s.add(event)
            return detail(tid, events + [event])
    except IntegrityError as exc:
        # The composite primary key arbitrates concurrent writes to the same revision.
        raise conflict() from exc
