"""Same-origin browser API and bounded, resumable server-sent events."""

import asyncio
import json
from collections import deque
from datetime import timedelta
from typing import Annotated, Literal
from uuid import uuid4

import anyio
from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from riskstream.api.dependencies import get_service
from riskstream.api.errors import AppError
from riskstream.api.routes.scoring import retry_ieee, score
from riskstream.api.schemas.common import IDENTIFIER
from riskstream.api.schemas.scoring import (
    DestType,
    IEEEReplayRequest,
    ScoreRequest,
    ScoreResponse,
    TransactionType,
)
from riskstream.api.security import Principal
from riskstream.api.timeline import RETRY, TRACE, Trace, timeline
from riskstream.console import cases, clock, governance, policy_lab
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
from riskstream.inference.explanation import ExplanationUnavailable
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import AuditEventRow, ConsoleEvent, ConsoleItem, ConsoleJob, ConsoleSession
from riskstream.storage.repositories import ieee_replay
from riskstream.streaming.ieee_replay import payments

router = APIRouter(prefix="/v1/console", tags=["console"])
router.include_router(cases.router)
router.include_router(clock.router)
router.include_router(governance.router)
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
                analyst=user.analyst, csrf=user.csrf, expires=user.expires)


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


@router.post("/preview")
def preview(body: Replay, user: Presenter):
    """Read only the first canonical payment. Never send features or ground truth."""
    try:
        size = validate_range(body.model_dump())
        first = next(iter(payments("preview", body.split, body.offset, 1)))
    except ValueError as exc:
        raise AppError(422, "invalid_range", str(exc)) from exc
    except (OSError, StopIteration) as exc:
        raise AppError(503, "source_unavailable", "Canonical split unavailable") from exc
    return dict(size=size, transaction_id=first.transaction_id, amount=first.fields["amount"],
                event_time_s=first.fields["event_time_s"], last_offset=body.offset + body.count - 1)


class Payment(Body):
    step: int = Field(ge=1, le=744)
    type: TransactionType
    amount: float = Field(gt=0, le=100_000_000, allow_inf_nan=False)
    orig_balance_before: float = Field(ge=0, le=1e12, allow_inf_nan=False)
    orig_account_id: str = Field(pattern=IDENTIFIER)
    dest_account_id: str = Field(pattern=IDENTIFIER)
    dest_type: DestType


@router.post("/paysim", response_model=ScoreResponse)
def simulate(request: Request, response: Response, body: Payment, user: Presenter, key: Key):
    """Use the PaySim service and its persistent idempotency check with isolated demo IDs."""
    if body.orig_account_id == body.dest_account_id:
        raise AppError(422, "same_account", "Choose different sender and recipient accounts")
    prefix = "sim_" + digest(user.owner)[:16] + "_"
    payment = ScoreRequest(
        transaction_id=prefix + digest(key)[:32],
        timestamp=request.app.state.cfg.simulation_epoch + timedelta(hours=body.step - 1),
        orig_account_id=prefix + digest(body.orig_account_id)[:32],
        dest_account_id=prefix + digest(body.dest_account_id)[:32],
        type=body.type, amount=body.amount, orig_balance_before=body.orig_balance_before, dest_type=body.dest_type,
    )
    response.headers["Cache-Control"] = "no-store"
    actor = Principal("console." + digest(user.owner)[:32], frozenset(), None)
    return score(payment, response, actor, get_service(request))


Rate = Annotated[float | None, Query(ge=0, le=1, allow_inf_nan=False)]


@router.get("/scenarios/{scenario}/performance")
def performance(request: Request, response: Response, scenario: str, user: Viewer,
                view: Literal["performance", "drift"] = "performance",
                transaction_id: str | None = Query(None, pattern=IDENTIFIER),
                role: Literal["champion", "canary"] = "champion"):
    """Observed performance for a single serving cohort within the verified scenario."""
    from riskstream.monitoring.ieee_live import report
    from riskstream.storage.models import IEEEClockRow

    response.headers["Cache-Control"] = "no-store"
    with sessions(request)() as s:
        job = scoped(s, scenario, user.owner)
        row = s.get(IEEEClockRow, scenario)
        if row is None:
            raise AppError(409, "clock_required", "Advance the simulation clock to begin monitoring.")
        if (row.split != job.spec["split"] or row.start_offset != job.spec["offset"]
                or row.scored_count != job.spec["count"] or utc(row.epoch) != request.app.state.cfg.simulation_epoch
                or clock.anchor(s, job, utc(row.epoch)) is None):
            raise AppError(409, "clock_range", "The saved clock does not match this replay.")
        result = report(s, scenario, None, None, transaction_id, role, view=view)
        if view == "drift":
            from riskstream.config import PROJECT_ROOT
            from riskstream.console.retraining import latest_run

            result["offline_run"] = latest_run(PROJECT_ROOT / "reports" / "retrain", result["model_version"])
        return result


@router.get("/scenarios/{scenario}/transactions/{tid}/policy-lab")
def policy_comparison(request: Request, response: Response, scenario: str, tid: str, user: Viewer,
                      review: Rate = None, decline: Rate = None, capacity: Rate = None,
                      review_cost: float | None = Query(None, ge=0, le=100000, allow_inf_nan=False),
                      cursor: int | None = Query(None, ge=1, le=2**63 - 1)):
    """Preview alternative decisions without writing policy, score or label state."""
    response.headers["Cache-Control"] = "no-store"
    with sessions(request)() as s:
        return policy_lab.simulate(s, scenario, tid, user.owner, cursor, review=review, decline=decline,
                                   capacity=capacity, review_cost=review_cost)


@router.get("/scenarios/{scenario}/transactions/{tid}/explanation")
def explanation(request: Request, response: Response, scenario: str, tid: str, user: Viewer):
    """Explain only this workspace's committed decision, without consulting outcomes."""
    response.headers["Cache-Control"] = "no-store"
    key = ieee_replay.event_key(scenario, tid)
    with sessions(request)() as s:
        scoped(s, scenario, user.owner)
        if s.get(ConsoleItem, (scenario, tid)) is None:
            raise AppError(404, "payment_missing", "Payment not found in this scenario")
        row = ieee_replay.lookup(s, scenario, tid)
        if row is None:
            raise AppError(409, "pending", "Wait for the decision to commit before explaining it.")
        result, features, amount = row.result, row.features, float(row.amount)
        audit = s.scalar(select(AuditEventRow.details).filter_by(subject=key, event_type=TRACE))
        evidence = (audit or {}).get("explanation", {})
    # Release the DB connection before attribution. Never select a model from a browser path.
    state = request.app.state
    runtime = state.runtimes["ieee_cis"]
    rollout = state.rollouts.get("ieee_cis")
    model = runtime.model
    if result["role"] == "canary":
        model = rollout.candidate.model if rollout else None
    try:
        report = state.explainer.explain(model, runtime.registry, result, features, amount, evidence)
    except ExplanationUnavailable as exc:
        raise AppError(409, "explanation_unavailable", str(exc)) from exc
    return dict(scenario_id=scenario, transaction_id=tid, trace_id=key, **report)


@router.get("/scenarios/{scenario}/transactions/{tid}/lifecycle")
def lifecycle(request: Request, response: Response, scenario: str, tid: str, user: Viewer):
    """Join producer evidence to the clock-gated scoring trace, including in-flight items."""
    response.headers["Cache-Control"] = "no-store"
    with sessions(request)() as s:
        job = scoped(s, scenario, user.owner)
        if s.get(ConsoleItem, (scenario, tid)) is None:
            raise AppError(404, "payment_missing", "No queued payment with that ID in this scenario")
        key = ieee_replay.event_key(scenario, tid)
        query = select(ConsoleEvent.payload).where(
            ConsoleEvent.scenario_id == scenario, ConsoleEvent.cursor <= job.cursor,
            ConsoleEvent.payload["transaction_id"].as_string() == tid,
            ConsoleEvent.payload["kind"].as_string().in_((
                "queued_for_broker", "broker_acknowledged", "decision_committed",
                "duplicate", "relay_retry_pending", "outbox_published",
            )),
        ).order_by(ConsoleEvent.cursor.desc()).limit(101)
        events = list(s.scalars(query))
        # Do not forward journal details. Only timeline() can release an outcome.
        fields = ("cursor", "kind", "recorded_at", "attempt_id", "event_time_s")
        checkpoints = [{k: event.get(k) for k in fields} for event in reversed(events[:100])]
        row = ieee_replay.lookup(s, scenario, tid)
        trace = timeline(s, row, retry_limit=25) if row else None
        retry_count = s.scalar(select(func.count()).select_from(AuditEventRow).filter_by(
            subject=key, event_type=RETRY)) if row else 0
        return dict(scenario_id=scenario, transaction_id=tid, trace_id=key, cursor=job.cursor,
                    state=job.state, checkpoints=checkpoints, truncated=len(events) > 100,
                    trace=trace, retry_count=retry_count)


@router.post("/scenarios/{scenario}/transactions/{tid}/retry")
def retry(request: Request, scenario: str, tid: str, user: Presenter, key: Key):
    """Retry a committed payment at the scoring boundary without publishing a new payment."""
    if "X-IEEE-Delivery" in request.headers:
        raise AppError(422, "invalid_delivery", "Only HTTP retries are supported")
    with sessions(request).begin() as s:
        scoped(s, scenario, user.owner, lock=True)
        command = digest(f"retry/{scenario}/{key}")
        prior = s.scalar(select(ConsoleEvent).filter_by(command=command))
        if prior:
            if prior.payload["transaction_id"] != tid:
                raise AppError(409, "key_conflict", "This key already retried another payment")
            return prior.payload["details"]
        row = ieee_replay.lookup(s, scenario, tid)
        if row is None:
            raise AppError(404, "payment_missing", "Select a committed payment in this scenario")
        payment = IEEEReplayRequest(scenario_id=scenario, transaction_id=tid, fields=row.fields)
        fingerprint = ieee_replay.fingerprint(payment.fields)
        trace = Trace(request, payment, "console." + user.owner)
        trace.attempt_id = uuid4().hex
        stored = retry_ieee(s, row, fingerprint, trace, command=command)
        return stored.model_dump(include={"model_version", "policy_version", "fraud_probability", "decision", "role"})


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
        raise AppError(422, "invalid_range", str(exc)) from exc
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
