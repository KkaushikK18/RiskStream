from __future__ import annotations

from fastapi import APIRouter, Depends, Path, Request, Response

from riskstream.api.dependencies import get_service, raise_service_error, require_role
from riskstream.api.errors import AppError
from riskstream.api.routes.transactions import _sessions
from riskstream.api.schemas.common import IDENTIFIER, ErrorResponse
from riskstream.api.schemas.scoring import LabelRequest, LabelResponse
from riskstream.api.security import Principal
from riskstream.inference.predictor import ScoringService, ServiceError
from riskstream.labels.ieee import Advance, Clock, advance, snapshot
from riskstream.storage.database import utc
from riskstream.storage.models import IEEEClockRow

router = APIRouter(prefix="/v1", tags=["labels"])
ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 404, 409, 413, 422, 429, 503)}


@router.post("/labels", response_model=LabelResponse, status_code=201,
             responses={200: {"model": LabelResponse, "description": "Identical label already recorded"}, **ERRORS},
             summary="Record the known outcome of a scored transaction")
def record_label(req: LabelRequest, response: Response, principal: Principal = Depends(require_role("labeler")),
                 service: ScoringService = Depends(get_service)) -> LabelResponse:
    """Attach the eventual outcome (fraud or not) to a transaction.

    * **201**: recorded, with `available_at` = time of receipt (used for delayed-label analysis).
    * **200**: the identical label was already recorded.
    * **404**: the transaction does not exist.
    * **409**: a different label exists. Labels are never overwritten.
    * **422**: `label_time` is before the transaction or in the future.
    """
    try:
        r = service.record_label(req, principal.name)
    except ServiceError as exc:
        raise_service_error(exc)
    response.status_code = 200 if r.idempotent_replay else 201
    row = r.row
    return LabelResponse(transaction_id=row.transaction_id, is_fraud=row.is_fraud, source=row.source,
                         label_time=utc(row.label_time), available_at=utc(row.available_at),
                         idempotent_replay=r.idempotent_replay)


CLOCK = "/ieee-cis/scenarios/{scenario_id}/clock"


@router.get(CLOCK, responses=ERRORS)
def read_clock(request: Request, scenario_id: str = Path(pattern=IDENTIFIER),
               _: Principal = Depends(require_role("reader"))) -> Clock:
    with _sessions(request)() as session:
        row = session.get(IEEEClockRow, scenario_id)
        if row is None:
            raise AppError(404, "clock_not_found", "Scenario clock has not started")
        return snapshot(session, row)


@router.post(CLOCK, responses=ERRORS)
def advance_clock(request: Request, batch: Advance, scenario_id: str = Path(pattern=IDENTIFIER),
                  principal: Principal = Depends(require_role("labeler"))) -> Clock:
    """Set time to the last scored event in a canonical range plus elapsed_s."""
    pipeline = request.app.state.runtimes["ieee_cis"].ieee_features
    if pipeline is None:
        raise AppError(503, "simulation_unavailable", "IEEE feature contract unavailable")
    with _sessions(request).begin() as session:
        return advance(session, scenario_id, batch, principal.name, request.app.state.cfg.simulation_epoch,
                       list(pipeline.input_names))
