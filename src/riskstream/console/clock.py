"""Console time is an absolute offset from the final canonical payment."""

from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, func, select

from riskstream.api.errors import AppError
from riskstream.console.access import Identity, identity, presenter, sessions
from riskstream.console.journal import scoped
from riskstream.labels.ieee import Advance, advance, snapshot
from riskstream.monitoring.performance_sources import IEEE_DAY0_SECONDS
from riskstream.storage.database import utc
from riskstream.storage.models import AuditEventRow, ConsoleItem, IEEEClockRow, IEEEReplayRow

router = APIRouter(prefix="/scenarios/{scenario}/clock")


class Target(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", str_strip_whitespace=True)
    elapsed_s: int = Field(ge=0, le=365 * 86400)
    reason: str = Field(min_length=1, max_length=240, pattern=r"^[^\x00]+$")


def anchor(s, job, epoch):
    if job.counters["committed"] != job.spec["count"]:
        return None
    score = IEEEReplayRow
    count, last = s.execute(select(func.count(), func.max(score.event_time_s)).join(
        ConsoleItem, and_(ConsoleItem.scenario_id == score.scenario_id,
                          ConsoleItem.transaction_id == score.transaction_id,
                          ConsoleItem.digest == score.request_sha256)
    ).where(score.scenario_id == job.id)).one()
    if count != job.spec["count"]:
        raise AppError(409, "clock_incomplete", "Payment records do not reconcile with this scenario")
    return epoch + timedelta(seconds=last - IEEE_DAY0_SECONDS)


@router.get("")
def read(request: Request, response: Response, scenario: str, user: Annotated[Identity, Depends(identity)]):
    response.headers["Cache-Control"] = "no-store"
    with sessions(request)() as s:
        job = scoped(s, scenario, user.owner)
        epoch = request.app.state.cfg.simulation_epoch
        base = anchor(s, job, epoch)
        row = s.get(IEEEClockRow, scenario)
        clock = snapshot(s, row) if row else None
        count = job.spec["count"]
        if clock and (not base or clock.count != count or clock.split != job.spec["split"]
                      or clock.offset != job.spec["offset"] or utc(row.epoch) != epoch or clock.as_of < base):
            raise AppError(409, "clock_range", "Existing clock uses a different range. Start a fresh replay.")
        history = []
        if clock:
            events = select(AuditEventRow).filter_by(
                event_type="ieee.clock.advanced", subject=scenario
            ).order_by(AuditEventRow.id.desc()).limit(10)
            for event in s.scalars(events):
                d = event.details
                if datetime.fromisoformat(d["as_of"]) <= clock.as_of:
                    history.append(dict(actor=event.actor, at=utc(event.created_at), reason=d.get("reason"),
                                        as_of=d["as_of"], observed=d["observed"]))
        return dict(scenario_id=scenario, count=count, committed=job.counters["committed"], base=base,
                    as_of=clock.as_of if clock else None, observed=clock.observed if clock else 0,
                    elapsed_s=int((clock.as_of - base).total_seconds()) if clock else None, history=history)


@router.post("")
def move(request: Request, response: Response, scenario: str, body: Target,
         user: Annotated[Identity, Depends(presenter)]):
    response.headers["Cache-Control"] = "no-store"
    epoch = request.app.state.cfg.simulation_epoch
    with sessions(request).begin() as s:
        job = scoped(s, scenario, user.owner)
        if anchor(s, job, epoch) is None:
            raise AppError(409, "batch_incomplete", "Wait for every payment to be scored")
        pipeline = request.app.state.runtimes["ieee_cis"].ieee_features
        if pipeline is None:
            raise AppError(503, "simulation_unavailable", "IEEE feature contract unavailable")
        batch = Advance(**{k: job.spec[k] for k in ("split", "offset", "count")}, elapsed_s=body.elapsed_s)
        return advance(s, scenario, batch, "console." + user.owner, epoch,
                       list(pipeline.input_names), reason=body.reason)
