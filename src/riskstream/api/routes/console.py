"""Same-origin browser API and bounded, resumable server-sent events."""

import asyncio
import json
from collections import deque
from typing import Annotated, Literal
from uuid import uuid4

import anyio
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from riskstream.api.errors import AppError
from riskstream.console.access import (
    COOKIE,
    LIFETIME,
    Identity,
    exchange,
    identity,
    presenter,
    same_origin,
    sessions,
)
from riskstream.console.journal import digest, emit, scoped, snapshot
from riskstream.console.runner import validate_range
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import ConsoleEvent, ConsoleJob, ConsoleSession

router = APIRouter(prefix="/v1/console", tags=["console"])
Viewer = Annotated[Identity, Depends(identity)]
Presenter = Annotated[Identity, Depends(presenter)]
Key = Annotated[str, Header(alias="Idempotency-Key", pattern=r"^[A-Za-z0-9_.-]{8,100}$")]


class Body(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Pairing(Body):
    code: str = Field(min_length=32, max_length=100)


class Replay(Body):
    dataset: Literal["ieee_cis"] = "ieee_cis"
    split: Literal["val", "test"]
    offset: int = Field(0, ge=0, le=1_000_000)
    count: int = Field(ge=1, le=10_000)
    rate: int = Field(10, ge=1, le=50)


class Control(Body):
    revision: int = Field(ge=1)


def describe(user):
    return dict(owner=user.owner, role="viewer" if user.viewer else "presenter",
                csrf=user.csrf, expires=user.expires)


@router.post("/session")
def login(request: Request, response: Response, body: Pairing):
    same_origin(request)
    with sessions(request).begin() as s:
        user = exchange(s, body.code)
    response.set_cookie(COOKIE, user.token, max_age=LIFETIME, httponly=True, samesite="strict",
                        path="/v1/console", secure=request.url.scheme == "https")
    response.headers["Cache-Control"] = "no-store"
    return describe(user)


@router.get("/session")
def session_info(response: Response, user: Viewer):
    response.headers["Cache-Control"] = "no-store"
    return describe(user)


@router.delete("/session", status_code=204)
def logout(request: Request, response: Response, user: Viewer):
    with sessions(request).begin() as s:
        row = s.get(ConsoleSession, digest(user.token))
        if row:
            row.expires = utcnow()
    response.delete_cookie(COOKIE, path="/v1/console")


@router.post("/scenarios", status_code=202)
def create(request: Request, body: Replay, user: Presenter, key: Key):
    factory = sessions(request)
    spec = body.model_dump()
    create_key = digest(user.owner + "/" + key)
    lookup = select(ConsoleJob).filter_by(creation_key=create_key)
    with factory() as s:
        existing = s.scalar(lookup)
        if existing:
            return replayed(existing, spec)
    if request.app.state.runtimes["ieee_cis"].model is None:
        raise AppError(503, "model_unavailable", "IEEE scoring unavailable")
    try:
        validate_range(spec)
    except ValueError as exc:
        raise AppError(422, "invalid_range", "Range exceeds the canonical split") from exc
    except OSError as exc:
        raise AppError(503, "source_unavailable", "Canonical split unavailable") from exc
    try:
        with factory.begin() as s:
            job = ConsoleJob(id="cs_" + uuid4().hex, owner=user.owner, creation_key=create_key, spec=spec,
                             state="queued", revision=1, cursor=0, available=utcnow(),
                             counters=dict(published=0, committed=0, duplicates=0, relayed=0, relay_failures=0))
            s.add(job)
            emit(s, job, "created")
            return snapshot(job)
    except IntegrityError:
        with factory() as s:
            existing = s.scalar(lookup)
            if not existing:
                raise
            return replayed(existing, spec)


def replayed(job, spec):
    if job.spec != spec:
        raise AppError(409, "key_conflict", "This key already created a different replay")
    return snapshot(job)


@router.get("/scenarios")
def history(request: Request, user: Viewer, limit: int = Query(25, ge=1, le=100)):
    with sessions(request)() as s:
        return [snapshot(job) for job in s.scalars(select(ConsoleJob).filter_by(owner=user.owner)
                .order_by(ConsoleJob.updated.desc(), ConsoleJob.id).limit(limit))]


@router.get("/scenarios/{scenario}")
def read(request: Request, scenario: str, user: Viewer):
    with sessions(request)() as s:
        return snapshot(scoped(s, scenario, user.owner))


@router.get("/scenarios/{scenario}/overview")
def overview(request: Request, response: Response, scenario: str, user: Viewer):
    """Capture a high-water mark. Concurrent commits above it arrive via SSE."""
    response.headers["Cache-Control"] = "no-store"
    with sessions(request)() as s:
        job = scoped(s, scenario, user.owner)
        totals = dict(APPROVE=0, REVIEW=0, DECLINE=0)
        bins = [0] * 10
        recent = deque(maxlen=100)
        query = select(ConsoleEvent.payload).where(
            ConsoleEvent.scenario_id == scenario, ConsoleEvent.cursor <= job.cursor,
            ConsoleEvent.payload["kind"].as_string() == "decision_committed",
        ).order_by(ConsoleEvent.cursor)
        for event in s.scalars(query.execution_options(yield_per=256)):
            details = event["details"]
            totals[details["decision"]] += 1
            bins[min(9, int(details["fraud_probability"] * 10))] += 1
            recent.appendleft(event)
        if sum(totals.values()) != job.counters["committed"]:
            raise AppError(409, "incomplete_history", "Decision history is incomplete")
        return dict(job=snapshot(job), totals=totals, bins=bins, recent=list(recent))


@router.post("/scenarios/{scenario}/{action}")
def control(request: Request, scenario: str, action: Literal["pause", "resume"], body: Control,
            user: Presenter, key: Key):
    with sessions(request).begin() as s:
        job = scoped(s, scenario, user.owner, lock=True)
        command = digest(scenario + "/" + key)
        prior = s.scalar(select(ConsoleEvent).filter_by(command=command))
        details = dict(action=action, revision=body.revision)
        if prior:
            if prior.payload["details"] != details:
                raise AppError(409, "key_conflict", "Control key used for a different request")
            return snapshot(job)
        allowed = ("queued", "running") if action == "pause" else ("paused", "failed")
        if job.revision != body.revision or job.state not in allowed:
            raise AppError(409, "state_conflict", "Refresh the current scenario before changing it")
        job.revision += 1
        job.state = "paused" if action == "pause" else "queued"
        job.lease = job.error = None
        job.available = utcnow()
        emit(s, job, action, details=details, command=command)
        return snapshot(job)


def page(factory, user, scenario, cursor):
    with factory() as s:
        session = s.get(ConsoleSession, digest(user.token))
        if not session or utc(session.expires) <= utcnow():
            raise AppError(401, "session_expired", "Pair this browser again")
        job = scoped(s, scenario, user.owner)
        if cursor > job.cursor:
            raise AppError(409, "cursor_invalid", "Refresh the scenario snapshot")
        rows = list(s.scalars(select(ConsoleEvent.payload).where(
            ConsoleEvent.scenario_id == scenario, ConsoleEvent.cursor > cursor,
            ConsoleEvent.cursor <= job.cursor).order_by(ConsoleEvent.cursor).limit(100)))
        if len(rows) != min(job.cursor - cursor, 100) or any(
            r["cursor"] != cursor + i for i, r in enumerate(rows, 1)
        ):
            raise AppError(410, "cursor_expired", "Refresh the scenario snapshot")
        return rows


@router.get("/scenarios/{scenario}/events", response_class=StreamingResponse)
def events(request: Request, scenario: str, user: Viewer, after: int = Query(0, ge=0),
           last_event_id: int | None = Header(None, ge=0), once: bool = False):
    factory = sessions(request)
    start = last_event_id if last_event_id is not None else after
    initial = page(factory, user, scenario, start)

    async def stream():
        cursor, rows, idle = start, initial, 0
        yield "retry: 1500\n\n"
        while True:
            for row in rows:
                cursor = row["cursor"]
                yield f"id: {cursor}\nevent: checkpoint\ndata: {json.dumps(row, separators=(',', ':'))}\n\n"
            if once or await request.is_disconnected():
                return
            if len(rows) < 100:
                idle = idle + 1 if not rows else 0
                if idle >= 20:
                    yield ": heartbeat\n\n"
                    idle = 0
                await asyncio.sleep(0.5)
            try:
                rows = await anyio.to_thread.run_sync(page, factory, user, scenario, cursor)
            except AppError as exc:
                yield f"event: reset\ndata: {json.dumps({'code': exc.code})}\n\n"
                return

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
