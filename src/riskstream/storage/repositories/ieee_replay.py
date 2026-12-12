"""Scenario-scoped IEEE decisions. The unique insert arbitrates concurrent retries."""

import hashlib
import json
import math
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from riskstream.storage.models import IEEEReplayRow
from riskstream.storage.repositories.events import TOPIC_IEEE_SCORED, add_outbox_event


def event_key(scenario: str, transaction: str) -> str:
    return hashlib.sha256(f"{scenario}/{transaction}".encode()).hexdigest()


def fingerprint(fields: dict) -> str:
    canonical = json.dumps(fields, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


def lookup(session: Session, scenario: str, transaction: str) -> IEEEReplayRow | None:
    return session.scalar(select(IEEEReplayRow).filter_by(scenario_id=scenario, transaction_id=transaction))


def history(session: Session, scenario: str, before: int | None, limit: int):
    query = select(IEEEReplayRow.id, IEEEReplayRow.result).filter_by(scenario_id=scenario)
    if before is not None:
        query = query.where(IEEEReplayRow.id < before)
    return session.execute(query.order_by(IEEEReplayRow.id.desc()).limit(limit)).all()


def store(session: Session, *, fields: dict, features: dict, result: dict, digest: str, actor: str,
          review_limit: float | None = None) -> bool:
    scenario = result["scenario_id"]
    transaction = result["transaction_id"]
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    statement = insert(IEEEReplayRow).values(
        scenario_id=scenario, transaction_id=transaction, amount=Decimal(str(fields["amount"])),
        event_time_s=fields["event_time_s"], request_sha256=digest, submitted_by=actor,
        fields=fields, features={k: v if math.isfinite(v) else None for k, v in features.items()},
        result=result, review_limit=review_limit,
    ).on_conflict_do_nothing(index_elements=["scenario_id", "transaction_id"]).returning(IEEEReplayRow.id)
    if session.scalar(statement) is None:
        return False

    # PaySim cleanup matches payload.transaction_id. Keep the IEEE source ID scoped separately.
    key = event_key(scenario, transaction)
    add_outbox_event(session, TOPIC_IEEE_SCORED, key, {
        "role": result.get("role", "champion"), "trace_id": key, "dataset": "ieee_cis", "scenario_id": scenario, "source_transaction_id": transaction,
        "event_time_s": fields["event_time_s"], "amount": fields["amount"],
        **{k: result[k] for k in ("model_version", "feature_version", "policy_version",
                                   "fraud_probability", "decision", "scored_at")},
    })
    return True
