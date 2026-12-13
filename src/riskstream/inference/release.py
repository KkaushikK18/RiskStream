"""Release state is shared by API replicas. Artifact paths come only from trusted local settings."""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
from sqlalchemy import select, text

from riskstream.config import PROJECT_ROOT, resolve_path
from riskstream.inference.decision_policy import Decision
from riskstream.inference.model_loader import LoadedModel, load_serving_model
from riskstream.models.evaluation import CostMatrix
from riskstream.monitoring.performance_sources import default_policy
from riskstream.storage.database import utcnow
from riskstream.storage.models import AuditEventRow, ModelDeploymentRow, ModelEvaluationRow
from riskstream.storage.repositories.events import add_audit_event

STEPS = (1, 5, 25, 100)
MIN_PAIRS = 100
MAX_MS = 100
MAX_KS = 0.20


def selected(key, percent):
    bucket = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big") % 100
    return bucket < percent


def fingerprint(model):
    digest = hashlib.sha256()
    for file in ("model.joblib", "calibrator.joblib", "metadata.json"):
        digest.update(hashlib.sha256((Path(model.bundle_path) / file).read_bytes()).digest())
    digest.update(Path(model.policy.path).read_bytes())
    return digest.hexdigest()


def action_costs(p, amount, cm):
    """Expected simulated losses in tie-breaking order, shared with the explanation reader."""
    loss = p * (cm.fraud_loss_fixed + cm.fraud_loss_amount_fraction * amount)
    return dict(APPROVE=loss, REVIEW=cm.review_cost + (1 - cm.review_fraud_catch_rate) * loss,
                DECLINE=(1 - p) * (cm.false_decline_cost + cm.false_decline_amount_fraction * amount))


@dataclass
class Candidate:
    dataset: str
    baseline: LoadedModel
    model: LoadedModel
    identity: dict
    costs: CostMatrix
    approval: dict

    def score(self, features, amount):
        p = self.model.predict_one(features)
        if self.identity["strategy"] == "threshold":
            return p, self.model.policy.decide(p)
        risks = tuple(action_costs(p, amount, self.costs).values())
        choices = (Decision("APPROVE", "LOW"), Decision("REVIEW", "MEDIUM"), Decision("DECLINE", "HIGH"))
        return p, choices[risks.index(min(risks))]


def load_candidate(runtime, dataset, spec):
    if runtime.model is None:
        raise ValueError("Baseline unavailable")
    base = runtime.model
    alias = spec.get("alias")
    if alias:
        from riskstream.training.compare import _client

        version = _client().get_model_version_by_alias(spec["registry"], alias)
        name = version.tags.get("model_version") or version.tags.get("bundle", "").replace(chr(92), "/").split("/")[-1]
        if not name or name in (".", "..") or Path(name).name != name:
            raise ValueError("Invalid registry artifact name")
        paths = [PROJECT_ROOT / "models" / kind / name for kind in ("challengers", "candidates")]
        bundle = next(p for p in paths if p.is_dir())
    else:
        bundle = resolve_path(Path(spec.get("bundle", base.bundle_path)))
    policy = resolve_path(Path(spec["policy"])) if spec.get("policy") else default_policy(bundle, dataset)
    model = load_serving_model(bundle, policy, runtime.registry, False)
    if alias and model.model_version != name:
        raise ValueError("Alias and local artifact disagree")
    if model.feature_names != base.feature_names or model.bundle.metadata["dataset"] != base.bundle.metadata["dataset"]:
        raise ValueError("Candidate must match baseline dataset and ordered features")
    if (model.model_version, model.policy.policy_version) == (base.model_version, base.policy.policy_version):
        raise ValueError("Candidate must have a distinct model or policy version")
    if model.model_version == base.model_version:
        for file in ("model.joblib", "calibrator.joblib", "metadata.json"):
            if (bundle / file).read_bytes() != (Path(base.bundle_path) / file).read_bytes():
                raise ValueError("Policy-only changes require identical model artifacts")
    raw = json.loads(policy.read_bytes())
    strategy = raw.get("strategy", "threshold")
    if strategy not in ("threshold", "amount_aware"):
        raise ValueError("Unknown decision strategy")
    costs = CostMatrix.from_config(dataset=dataset)
    identity = dict(baseline=fingerprint(base), candidate=fingerprint(model), strategy=strategy,
                    costs=asdict(costs), baseline_version=base.model_version,
                    baseline_policy=base.policy.policy_version)
    return Candidate(dataset, base, model, identity, costs, raw.get("approval", {}))


def active(s, dataset, lock=False):
    if lock and s.get_bind().dialect.name == "postgresql":
        s.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": 81001 if dataset == "paysim" else 81002})
    return s.scalar(select(ModelDeploymentRow).filter_by(rollout_dataset=dataset, status="active")
                    .order_by(ModelDeploymentRow.id.desc()).limit(1).execution_options(populate_existing=True))


def samples(s, generation, limit=None):
    q = select(AuditEventRow.details).filter_by(event_type=f"rollout.sample.{generation}").order_by(
        AuditEventRow.id.desc())
    return list(s.scalars(q.limit(limit)))


def guard(pairs, limit):
    for pair in pairs:
        if pair.get("error"):
            return "latency" if pair["error"] == "latency" else "candidate_error"
    if any(p["ms"] > MAX_MS for p in pairs):
        return "latency"
    if len(pairs) < MIN_PAIRS:
        return None
    if sum(p["decision"] == "REVIEW" for p in pairs) / len(pairs) > limit:
        return "review_capacity"
    from riskstream.monitoring.drift import ks_statistic

    if ks_statistic(np.array([p["base_p"] for p in pairs]), np.array([p["p"] for p in pairs])) > MAX_KS:
        return "score_shift"
    return None


def eligible(s, candidate):
    m, base, approval = candidate.model, candidate.baseline, candidate.approval
    if m.policy.approval_status != "approved" or not str(approval.get("approved_by") or "").strip():
        raise ValueError("Canary requires a named policy approval")
    if m.model_version == base.model_version:
        return
    ev = s.scalar(select(ModelEvaluationRow).filter_by(challenger_version=m.model_version)
                  .order_by(ModelEvaluationRow.id.desc()).limit(1))
    if not ev or not ev.passed or ev.champion_version != base.model_version or ev.id != approval.get("evaluation_id"):
        raise ValueError("Missing, failed or stale evaluation")
    result = ev.result
    if (result.get("dataset") != candidate.dataset or result.get("decision") != "promotable"
            or result.get("failed_gates") or candidate.identity["strategy"] != "threshold"):
        raise ValueError("Evaluation does not authorize this release")
    for key, model in (("champion", base), ("challenger", m)):
        proof = result[key]
        if (proof["model_version"] != model.model_version or proof["policy_version"] != model.policy.policy_version or
                proof["thresholds"] != dict(review=model.policy.review_threshold, decline=model.policy.decline_threshold)):
            raise ValueError("Evaluated policy changed")
    approvals = s.scalars(select(AuditEventRow.details).filter_by(event_type="model_promoted", subject=m.model_version))
    if not any(a.get("evaluation_id") == ev.id for a in approvals):
        raise ValueError("Missing Phase 7 promotion record")


def transition(s, dataset, actor, candidate=None, percent=0, reason="manual", expected=None):
    previous = active(s, dataset, lock=True)
    if expected is not None and (not previous or previous.id != expected):
        return None
    if not actor.strip() or len(actor) > 128:
        raise ValueError("A named operator is required")
    if candidate is None:
        if not previous or previous.rollout["mode"] == "baseline":
            raise ValueError("No rollout to roll back")
        config = previous.rollout | dict(mode="baseline", percent=0, reason=reason)
        fields = previous.rollout["fallback"]
    else:
        if dataset != candidate.dataset:
            raise ValueError("Wrong dataset")
        m = candidate.model
        limit = candidate.baseline.policy.review_queue_limit or 0.02
        limit = min(limit, m.policy.review_queue_limit or limit)
        if percent:
            eligible(s, candidate)
            if not previous or previous.rollout["mode"] == "baseline" or previous.rollout["identity"] != candidate.identity:
                raise ValueError("Shadow the exact release first")
            if percent not in STEPS or previous.rollout["percent"] != (0, *STEPS)[STEPS.index(percent)]:
                raise ValueError("Advance one stage at a time")
            pairs = samples(s, previous.id, MIN_PAIRS)
            if len(pairs) < MIN_PAIRS or guard(pairs, limit):
                raise ValueError("Need 100 healthy paired decisions at the current stage")
        elif previous and previous.rollout["mode"] == "canary":
            raise ValueError("Roll back before replacing a canary")
        fields = deployment_fields(m)
        config = dict(mode="canary" if percent else "shadow", percent=percent, identity=candidate.identity,
                      review_limit=limit, fallback=deployment_fields(candidate.baseline))
    if previous:
        previous.status = "inactive"
        previous.deactivated_at = utcnow()
    row = ModelDeploymentRow(**fields, rollout_dataset=dataset, rollout=config, status="active",
                             activated_at=utcnow(), activated_by=actor)
    s.add(row)
    s.flush()
    add_audit_event(s, "rollout.changed", actor, dataset, config | {"generation": row.id,
                    "previous": previous.id if previous else None, "model": row.model_version,
                    "policy": row.policy_version})
    return row


def deployment_fields(model):
    return dict(model_version=model.model_version, policy_version=model.policy.policy_version,
                feature_version=model.feature_version, bundle_path=model.bundle_path, policy_path=model.policy.path)
