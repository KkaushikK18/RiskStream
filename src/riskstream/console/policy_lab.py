"""Compare two threshold rules on one immutable prefix of a console scenario."""

from dataclasses import asdict, replace
from decimal import Decimal
from math import fsum, isfinite

from sqlalchemy import select

from riskstream.api.errors import AppError
from riskstream.config import thresholds_config
from riskstream.console.journal import scoped
from riskstream.inference.release import action_costs
from riskstream.models.evaluation import CostMatrix
from riskstream.storage.models import ConsoleEvent, IEEEReplayRow
from riskstream.storage.repositories.ieee_replay import event_key

ACTIONS = ("APPROVE", "REVIEW", "DECLINE")


def classify(p, review, decline):
    return "DECLINE" if p >= decline else "REVIEW" if p >= review else "APPROVE"


def summary(counts, costs, size, capacity, headroom):
    # Capacity is a fraction of traffic. Use decimal arithmetic before flooring to whole slots.
    slots = int(Decimal(str(capacity)) * size)
    reviews = counts["REVIEW"]
    planned = capacity * (1 - headroom)
    return dict(counts=counts, review_rate=reviews / size, capacity=capacity, planned_rate=planned,
                slots=slots, overflow=max(0, reviews - slots), over_plan=reviews / size > planned,
                expected_cost=fsum(costs))


def compare(rows, tid, *, review=None, decline=None, capacity=None, review_cost=None):
    """Rows are (transaction ID, amount, saved queue limit, original prediction)."""
    selected = next((r for r in rows if r[0] == tid), None)
    if selected is None:
        raise AppError(409, "pending", "The selected decision is not committed in this snapshot.")
    _, amount, limit, result = selected
    low, high = result["review_threshold"], result["decline_threshold"]
    if any(r[3]["review_threshold"] is None or r[3]["decline_threshold"] is None for r in rows):
        raise AppError(409, "unsupported_policy", "Amount-aware decisions require a separate cost policy simulation.")
    versions = ("model_version", "feature_version", "policy_version", "role", "review_threshold", "decline_threshold")
    if any(q != limit or any(row[k] != result[k] for k in versions) for _, _, q, row in rows):
        raise AppError(409, "mixed_policy", "Choose a scenario with one model, serving role and threshold policy.")
    cfg = thresholds_config("ieee_cis")
    settings = cfg["policy"]
    default_limit = settings["max_review_rate"] if limit is None else limit
    headroom = settings.get("review_queue_headroom", 0)
    review = low if review is None else review
    decline = high if decline is None else decline
    capacity = default_limit if capacity is None else capacity
    if not (0 <= review <= decline <= 1):
        raise AppError(422, "invalid_thresholds", "Review must be at or below decline, both between 0% and 100%.")
    base = CostMatrix(**cfg["cost_matrix"])
    cm = base if review_cost is None else replace(base, review_cost=review_cost)
    matrix = {a: dict.fromkeys(ACTIONS, 0) for a in ACTIONS}
    original_costs, proposed_costs = [], []
    for _, value, _, row in rows:
        p, action = row["fraud_probability"], row["decision"]
        if not (isfinite(p) and 0 <= p <= 1) or classify(p, low, high) != action:
            raise AppError(409, "inconsistent_score", "A stored decision cannot be reproduced from its cutoffs.")
        alternative = classify(p, review, decline)
        matrix[action][alternative] += 1
        losses = action_costs(p, float(value), cm)
        original_costs.append(losses[action])
        proposed_costs.append(losses[alternative])
    n = len(rows)
    before = {a: sum(matrix[a].values()) for a in ACTIONS}
    after = {a: sum(matrix[b][a] for b in ACTIONS) for a in ACTIONS}
    original = summary(before, original_costs, n, default_limit, headroom)
    proposed = summary(after, proposed_costs, n, capacity, headroom)
    score = result["fraud_probability"]
    return dict(size=n, identity={k: result[k] for k in versions}, transitions=matrix,
                payment=dict(amount=float(amount), probability=score, original=result["decision"],
                             proposed=classify(score, review, decline), costs=action_costs(score, float(amount), cm)),
                original=original, proposed=dict(**proposed, review_threshold=review, decline_threshold=decline),
                changes=n - sum(matrix[a][a] for a in ACTIONS), costs=asdict(cm),
                default_review_cost=base.review_cost, capacity_from_config=limit is None,
                cost_delta=proposed["expected_cost"] - original["expected_cost"])


def simulate(session, scenario, tid, owner, cursor, **options):
    job = scoped(session, scenario, owner)
    point = job.cursor if cursor is None else cursor
    event = session.get(ConsoleEvent, (scenario, point)) if 0 < point <= job.cursor else None
    if not event:
        raise AppError(409, "snapshot_missing", "Refresh the comparison to capture a valid scenario checkpoint.")
    expected = event.payload["counters"]["committed"]
    committed = select(ConsoleEvent.payload["transaction_id"].as_string()).where(
        ConsoleEvent.scenario_id == scenario, ConsoleEvent.cursor <= point,
        ConsoleEvent.payload["kind"].as_string() == "decision_committed")
    scores = IEEEReplayRow
    rows = session.execute(select(scores.transaction_id, scores.amount, scores.review_limit, scores.result).where(
        scores.scenario_id == scenario, scores.transaction_id.in_(committed))).all()
    if len(rows) != expected or len(rows) > job.spec["count"]:
        raise AppError(409, "incomplete_history", "The decision history is incomplete. Refresh the comparison.")
    report = compare(rows, tid, **options)
    return dict(scenario_id=scenario, transaction_id=tid, trace_id=event_key(scenario, tid), cursor=point,
                requested=job.spec["count"], partial=len(rows) < job.spec["count"], **report)
