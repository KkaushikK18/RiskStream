"""Read-only, dataset-level release evidence. No operator credentials or file paths."""

import json
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select

from riskstream.api.errors import AppError
from riskstream.console.access import Identity, identity, sessions
from riskstream.inference.release import MAX_KS, MAX_MS, MIN_PAIRS, STEPS, active, eligible
from riskstream.inference.release_cli import status
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import ModelDeploymentRow as Deployment
from riskstream.storage.models import ModelEvaluationRow as Evaluation

router = APIRouter()
REHEARSAL = Path(__file__).with_name("release_rehearsal.json")


def comparison(s, dataset, baseline, candidate):
    query = select(Evaluation).where(Evaluation.result["dataset"].as_string() == dataset)
    if candidate and candidate.model.model_version != baseline:
        query = query.where(Evaluation.challenger_version == candidate.model.model_version)
    row = s.scalar(query.order_by(Evaluation.id.desc()).limit(1))
    if not row:
        return None
    proof = row.result
    metrics = ("model_version", "policy_version", "pr_auc", "roc_auc", "ece", "brier",
               "total_cost", "cost_per_payment")
    return dict(
        id=row.id, recorded=utc(row.created_at), passed=row.passed,
        matches_baseline=bool(baseline and row.champion_version == baseline),
        window={k: proof.get("window", {}).get(k) for k in ("rows", "fraud", "first_day", "last_day")},
        gates=[{k: g.get(k) for k in ("name", "passed", "value", "threshold", "detail")}
               for g in proof.get("gates", [])],
        **{side: {k: proof.get(side, {}).get(k) for k in metrics} for side in ("champion", "challenger")},
    )


def candidate_state(s, candidate, current):
    if candidate is None:
        return None
    try:
        eligible(s, candidate)
        block = None
    except ValueError as exc:
        block = str(exc)
    except (KeyError, TypeError):
        block = "Incomplete approval evidence"
    return dict(model=candidate.model.model_version, policy=candidate.model.policy.policy_version,
                strategy=candidate.identity["strategy"], approval_block=block,
                matches_active=bool(current and current.rollout["mode"] != "baseline"
                                    and current.rollout["identity"] == candidate.identity))


@router.get("/releases/{dataset}")
def releases(request: Request, response: Response, dataset: Literal["ieee_cis", "paysim"],
             user: Annotated[Identity, Depends(identity)], generation: int | None = Query(None, ge=1)):
    """Authenticated aggregate status, intentionally independent of the selected replay."""
    response.headers["Cache-Control"] = "no-store"
    state = request.app.state
    controller = state.rollouts.get(dataset)
    candidate = controller.candidate if controller else None
    model = state.runtimes[dataset].model
    baseline = getattr(model, "model_version", None)
    with sessions(request)() as s:
        current = active(s, dataset)
        current_id = current.id if current else None
        if generation is not None:
            row = s.get(Deployment, generation)
            if not row or row.rollout_dataset != dataset:
                raise AppError(404, "generation_not_found", "No matching deployment generation")
        else:
            row = current
        evidence = status(s, dataset, row.id) if row else {"dataset": dataset, "mode": "baseline"}
        if row:
            cfg = row.rollout
            base = cfg.get("fallback", {})
            evidence.update(strategy=cfg["identity"]["strategy"], baseline_model=base.get("model_version"),
                            baseline_policy=base.get("policy_version"), activated_at=utc(row.activated_at))
        history = [dict(id=d.id, mode=d.rollout["mode"], percent=d.rollout["percent"],
                        model=d.model_version, policy=d.policy_version, reason=d.rollout.get("reason"),
                        activated_at=utc(d.activated_at), status=d.status)
                   for d in s.scalars(select(Deployment).filter_by(rollout_dataset=dataset)
                                      .order_by(Deployment.id.desc()).limit(50))]
        output = dict(dataset=dataset, checked_at=utcnow(), current_id=current_id,
                      mode=current.rollout["mode"] if current else "baseline",
                      baseline=baseline, policy=getattr(getattr(model, "policy", None), "policy_version", None),
                      loaded=candidate_state(s, candidate, current), evidence=evidence, history=history,
                      evaluation=comparison(s, dataset, baseline, candidate),
                      limits=dict(steps=STEPS, pairs=MIN_PAIRS, latency_ms=MAX_MS, ks=MAX_KS))
    output["rehearsal"] = None
    if dataset == "ieee_cis":
        try:
            output["rehearsal"] = json.loads(REHEARSAL.read_text(encoding="utf8"))
        except (OSError, ValueError):
            pass
    return output
