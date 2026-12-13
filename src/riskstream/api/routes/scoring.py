from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime
from time import perf_counter

from fastapi import APIRouter, Depends, Request, Response

from riskstream.api.dependencies import get_service, raise_service_error, require_role
from riskstream.api.errors import AppError
from riskstream.api.schemas.common import ErrorResponse
from riskstream.api.schemas.scoring import (
    IEEEReplayRequest,
    IEEEReplayResponse,
    Latency,
    ScoreRequest,
    ScoreResponse,
)
from riskstream.api.security import Principal
from riskstream.api.timeline import Trace
from riskstream.console.journal import decision as record_decision
from riskstream.inference.explanation import vector_digest
from riskstream.inference.model_loader import ModelLoadError
from riskstream.inference.predictor import ScoringService, ServiceError
from riskstream.inference.runtimes import ModelRuntime
from riskstream.storage.models import IEEEReplayRow
from riskstream.storage.repositories import ieee_replay

router = APIRouter(prefix="/v1", tags=["scoring"])

ERRORS = {code: {"model": ErrorResponse} for code in (401, 403, 409, 413, 422, 429, 503)}


def ieee_runtime(request: Request) -> ModelRuntime:
    runtime = request.app.state.runtimes["ieee_cis"]
    if runtime.model is None or runtime.ieee_features is None:
        raise AppError(503, "model_unavailable", "IEEE-CIS scoring is unavailable")
    return runtime


@router.get("/ieee-cis/input-fields", responses={code: ERRORS[code] for code in (401, 403, 429, 503)})
def ieee_input_fields(_: Principal = Depends(require_role("scorer")),
                      runtime: ModelRuntime = Depends(ieee_runtime)) -> list[str]:
    """Required canonical field names for the loaded IEEE-CIS replay model."""
    return list(runtime.ieee_features.input_names)


def retry_ieee(session, row: IEEEReplayRow, digest: str, trace: Trace, *, command=None) -> IEEEReplayResponse:
    """Return the immutable original and record one accepted retry in the caller's transaction."""
    if row.request_sha256 != digest:
        raise AppError(409, "transaction_id_conflict", "Different fields already recorded for this scenario and ID")
    stored = IEEEReplayResponse(**(row.result | {"idempotent_replay": True}))
    record_decision(session, row.scenario_id, row.transaction_id, digest, stored.model_dump(mode="json"),
                    True, trace.attempt_id, row.event_time_s, command=command)
    trace.save(session, retry=True)
    return stored


@router.post("/ieee-cis/score", status_code=201, responses={200: {"model": IEEEReplayResponse}, **ERRORS})
def score_ieee(req: IEEEReplayRequest, request: Request, response: Response,
               principal: Principal = Depends(require_role("scorer"))) -> IEEEReplayResponse:
    """Persist one IEEE decision. Identical retries return the original scoring snapshot."""
    trace = Trace(request, req, principal.name)
    sessions = request.app.state.sessions
    if sessions is None:
        raise AppError(503, "service_unavailable", "Database is not configured")
    try:
        digest = ieee_replay.fingerprint(req.fields)
    except ValueError as exc:
        raise AppError(422, "validation_error", "Invalid numeric input") from exc
    response.headers["Location"] = f"/v1/ieee-cis/transactions/{req.transaction_id}?scenario_id={req.scenario_id}"
    with sessions.begin() as session:
        previous = ieee_replay.lookup(session, req.scenario_id, req.transaction_id)
        if previous is not None:
            response.status_code = 200
            return retry_ieee(session, previous, digest, trace)

    runtime = ieee_runtime(request)
    rollout = request.app.state.rollouts.get("ieee_cis")
    with sessions.begin() as session:
        result, features, model, attempt = _predict_ieee(req, runtime, trace, session, rollout)
        inserted = ieee_replay.store(session, fields=req.fields, features=features,
                                     review_limit=model.policy.review_queue_limit,
                                     result=result.model_dump(mode="json"), digest=digest, actor=principal.name)
        if not inserted:
            previous = ieee_replay.lookup(session, req.scenario_id, req.transaction_id)
            if previous is None:
                raise AppError(503, "service_unavailable", "Concurrent result unavailable")
            response.status_code = 200
            return retry_ieee(session, previous, digest, trace)
        record_decision(session, req.scenario_id, req.transaction_id, digest, result.model_dump(mode="json"),
                        False, trace.attempt_id, req.fields["event_time_s"])
        evidence = None
        if getattr(model, "bundle_digest", None):
            evidence = dict(bundle=model.bundle_digest, vector=vector_digest(features, model.feature_names))
            if result.review_threshold is None:
                evidence["costs"] = asdict(rollout.candidate.costs)
        trace.save(session, evidence=evidence)
        if attempt and not attempt.shadow:
            rollout.save(session, attempt)
    if rollout:
        rollout.submit(attempt)
    return result


def _predict_ieee(req: IEEEReplayRequest, runtime: ModelRuntime, trace: Trace, session, rollout):
    start = perf_counter()
    try:
        features = runtime.ieee_features.transform(req.fields)
    except ValueError as exc:
        raise AppError(422, "validation_error", str(exc)) from exc
    prepared = perf_counter()
    trace.mark("features_prepared", prepared - start, count=len(features))
    model = runtime.model
    try:
        probability = model.predict_one(features)
        predicted = perf_counter()
        decision = model.policy.decide(probability)
        attempt = None
        if rollout:
            key = ieee_replay.event_key(req.scenario_id, req.transaction_id)
            model, probability, decision, attempt = rollout.choose(
                session, key, features, req.fields["amount"], probability, decision, req.scenario_id)
            predicted = perf_counter()
        trace.mark("prediction_generated", predicted - prepared, model_version=model.model_version)
    except ModelLoadError as exc:
        raise AppError(503, "model_unavailable", "IEEE-CIS prediction failed") from exc
    end = perf_counter()
    trace.mark("policy_applied", end - predicted, decision=decision.decision)
    canary = bool(attempt and attempt.served)
    amount_aware = canary and rollout.candidate.identity["strategy"] == "amount_aware"
    return IEEEReplayResponse(
        role="canary" if canary else "champion",
        scenario_id=req.scenario_id, transaction_id=req.transaction_id,
        fraud_probability=probability, decision=decision.decision, risk_level=decision.risk_level,
        model_version=model.model_version, feature_version=model.feature_version,
        policy_version=model.policy.policy_version, review_threshold=None if amount_aware else model.policy.review_threshold,
        decline_threshold=None if amount_aware else model.policy.decline_threshold, scored_at=datetime.now(UTC),
        latency=Latency(feature_ms=round((prepared - start) * 1000, 3),
                        inference_ms=round((end - prepared) * 1000, 3),
                        total_ms=round((end - start) * 1000, 3)),
    ), features, model, attempt


@router.post(
    "/score",
    response_model=ScoreResponse,
    status_code=201,
    responses={200: {"model": ScoreResponse, "description": "Idempotent replay of an earlier identical request"},
               **ERRORS},
    summary="Score a transaction",
)
def score(req: ScoreRequest, response: Response, principal: Principal = Depends(require_role("scorer")),
          service: ScoringService = Depends(get_service)) -> ScoreResponse:
    """Score one transaction and record the decision.

    * **201**: new transaction scored and stored.
    * **200**: the same `transaction_id` was already scored with identical content;
      the stored decision is returned (`idempotent_replay: true`). Retrying is safe.
    * **409**: the `transaction_id` exists with different content.
    * **503**: the model or database is unavailable. No decision is made: the
      service fails closed instead of approving unscored payments.
    """
    try:
        r = service.score(req, principal.name)
    except ServiceError as exc:
        raise_service_error(exc)
    response.status_code = 200 if r.idempotent_replay else 201
    response.headers["Location"] = f"/v1/transactions/{r.transaction_id}"
    return ScoreResponse(
        role=r.role, transaction_id=r.transaction_id, fraud_probability=r.fraud_probability, risk_level=r.risk_level,
        decision=r.decision, model_version=r.model_version, policy_version=r.policy_version,
        feature_version=r.feature_version, scored_at=r.scored_at, idempotent_replay=r.idempotent_replay,
        feature_source=r.feature_source,
        latency=Latency(feature_ms=round(r.feature_ms, 3), inference_ms=round(r.inference_ms, 3),
                        total_ms=round(r.total_ms, 3)),
    )
