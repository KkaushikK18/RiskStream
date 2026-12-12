"""Operator commands for isolated releases and paired outcome analysis."""

import json
from collections import Counter
from datetime import timedelta

import numpy as np
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from riskstream.config import AppConfig, get_settings
from riskstream.features.registry import get_registry
from riskstream.inference.release import (
    MIN_PAIRS,
    active,
    guard,
    load_candidate,
    samples,
    transition,
)
from riskstream.inference.runtimes import load_runtimes
from riskstream.labels.process import LabelConfig
from riskstream.models.evaluation import CostMatrix
from riskstream.monitoring.performance import decision_cost
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import (
    IEEEClockRow,
    IEEEOutcomeRow,
    IEEEReplayRow,
    LabelRow,
    ModelDeploymentRow,
    TransactionRow,
)
from riskstream.storage.repositories.ieee_replay import event_key


def known_labels(s, dataset, pairs):
    delay = timedelta(hours=LabelConfig.load(dataset).chargeback.max_hours)
    if dataset == "paysim":
        now = utcnow()
        query = select(LabelRow.transaction_id, LabelRow.is_fraud).join(TransactionRow).where(
            LabelRow.label_time <= now, LabelRow.available_at <= now, TransactionRow.event_time <= now - delay)
        return dict(s.execute(query).all())
    labels = {}
    for scenario in {p["scenario"] for p in pairs}:
        clock = s.get(IEEEClockRow, scenario)
        if not clock or not clock.score_ids:
            continue
        cutoff = (utc(clock.as_of) - delay - utc(clock.epoch)).total_seconds() + 86400
        rows = s.execute(select(IEEEReplayRow.transaction_id, IEEEOutcomeRow.is_fraud).join(IEEEOutcomeRow).where(
            IEEEReplayRow.scenario_id == scenario, IEEEReplayRow.id.in_(clock.score_ids),
            IEEEReplayRow.event_time_s <= cutoff, IEEEOutcomeRow.label_time <= clock.as_of))
        labels.update({event_key(scenario, tid): fraud for tid, fraud in rows})
    return labels


def summarize(pairs, labels, costs, prefix):
    decisions = [p[prefix + "decision"] for p in pairs]
    scores = [p[prefix + "p"] for p in pairs]
    result = {"decisions": dict(Counter(decisions)), "review_share": decisions.count("REVIEW") / len(pairs),
              "scores_p10_p50_p90": np.percentile(scores, [10, 50, 90]).tolist(), "mature_label_metrics": None}
    seen = [p for p in pairs if p["key"] in labels]
    if seen:
        y = np.array([labels[p["key"]] for p in seen], dtype=bool)
        dec = np.array([p[prefix + "decision"] for p in seen])
        amount = np.array([p["amount"] for p in seen])
        flagged = dec != "APPROVE"
        caught = int((flagged & y).sum())
        result["mature_label_metrics"] = {
            "n": len(seen), "precision_flagged": caught / int(flagged.sum()) if flagged.any() else None,
            "recall_flagged": caught / int(y.sum()) if y.any() else None,
            "cost": decision_cost(dec, y, amount, costs)}
    return result


def status(s, dataset, generation=None):
    row = s.get(ModelDeploymentRow, generation) if generation else active(s, dataset)
    if not row or row.rollout_dataset != dataset:
        if generation:
            raise ValueError("Unknown rollout generation")
        return {"dataset": dataset, "mode": "baseline"}
    cfg = row.rollout
    out = {"dataset": dataset, "generation": row.id, "status": row.status, "mode": cfg["mode"],
           "percent": cfg["percent"], "model": row.model_version, "policy": row.policy_version,
           "reason": cfg.get("reason"), "review_limit": cfg["review_limit"]}
    if cfg["mode"] == "baseline":
        return out
    records = samples(s, row.id)
    pairs = [p for p in records if not p.get("error")]
    out.update(attempts=len(records), errors=len(records) - len(pairs), served=sum(p["served"] for p in records),
               guard=guard(records[:MIN_PAIRS], cfg["review_limit"]), minimum_pairs=MIN_PAIRS)
    if pairs:
        labels = known_labels(s, dataset, pairs)
        costs = CostMatrix(**cfg["identity"]["costs"])
        out.update(agreement=sum(p["decision"] == p["base_decision"] for p in pairs) / len(pairs),
                   candidate_p95_ms=float(np.percentile([p["ms"] for p in pairs], 95)),
                   baseline=summarize(pairs, labels, costs, "base_"), candidate=summarize(pairs, labels, costs, ""))
    return out


def run(args):
    settings = get_settings()
    dataset = args.dataset
    engine = create_engine(settings.admin_database_url)
    with Session(engine) as s, s.begin():
        if args.command == "deploy":
            spec = settings.rollout_candidates.get(dataset)
            if not spec:
                raise ValueError("Configure ROLLOUT_CANDIDATES on both operator and API")
            if (args.mode == "canary") != bool(args.percent):
                raise ValueError("Only canary deployments require --percent")
            runtimes = load_runtimes(settings, get_registry(), AppConfig.load().require_approved_policy)
            candidate = load_candidate(runtimes[dataset], dataset, spec)
            transition(s, dataset, args.actor, candidate, args.percent)
        elif args.command == "rollback":
            transition(s, dataset, args.actor)
        result = status(s, dataset, getattr(args, "generation", None))
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0


def register(sub):
    for name in ("deploy", "rollout-status", "rollback"):
        p = sub.add_parser(name, help="Manage a dataset rollout")
        p.add_argument("--dataset", choices=["paysim", "ieee_cis"], required=True)
        if name == "deploy":
            p.add_argument("--mode", required=True, choices=["shadow", "canary"])
            p.add_argument("--percent", type=int, choices=[1, 5, 25, 100], default=0)
        if name == "rollout-status":
            p.add_argument("--generation", type=int)
        else:
            p.add_argument("--actor", required=True)
        p.set_defaults(func=run)
