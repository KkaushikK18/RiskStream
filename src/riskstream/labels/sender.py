"""Deliver simulated labels through the public API.

Reads each scored payment's decision from the database, looks up the true outcome in the dataset, plans the
labels (``labels.process``), and sends those that are known at the simulated time ``as_of`` through
``POST /v1/labels``. The API is the only writer: labels get the same validation, idempotency, audit event and
``transactions.labeled`` outbox event as a real labeler's.

Running it again is safe. A label that is already stored identically returns 200 (counted as ``replayed``); a
different label for the same payment is a 409 and is reported, never overwritten.
"""

from __future__ import annotations

import time
from collections import Counter
from datetime import datetime, timedelta
from typing import Any

import httpx
import polars as pl
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from riskstream.labels.process import LabelConfig, due_by, plan_labels, summarize
from riskstream.logging_config import get_logger
from riskstream.storage.database import session_scope, utc
from riskstream.storage.models import PredictionRow, TransactionRow

logger = get_logger(__name__)

MAX_ATTEMPTS = 4


def as_of_time(epoch: datetime, step: int) -> datetime:
    """Simulated time at the END of ``step``: step s covers hours [s-1, s) after the epoch."""
    return epoch + timedelta(hours=step)


def read_decisions(session: Session, from_step: int | None = None, to_step: int | None = None) -> pl.DataFrame:
    """Champion decisions of API-scored payments: transaction_id, step, event_time, decision."""
    stmt = (select(TransactionRow.transaction_id, TransactionRow.step, TransactionRow.event_time, PredictionRow.decision)
            .join(PredictionRow, PredictionRow.transaction_id == TransactionRow.transaction_id)
            .where(PredictionRow.role.in_(("champion", "canary"))))
    if from_step is not None:
        stmt = stmt.where(TransactionRow.step >= from_step)
    if to_step is not None:
        stmt = stmt.where(TransactionRow.step <= to_step)
    rows = session.execute(stmt.order_by(TransactionRow.step, TransactionRow.id)).all()
    return pl.DataFrame({
        "transaction_id": [r[0] for r in rows],
        "step": [r[1] for r in rows],
        "event_time": [utc(r[2]) for r in rows],
        "decision": [r[3] for r in rows],
    }, schema={"transaction_id": pl.String, "step": pl.Int64,
               "event_time": pl.Datetime("us", "UTC"), "decision": pl.String})


def latest_stored_step(session: Session) -> int | None:
    return session.execute(select(func.max(TransactionRow.step))).scalar()


def attach_truth(decisions: pl.DataFrame, truth: pl.DataFrame) -> tuple[pl.DataFrame, int]:
    """Join the true outcome; payments with no ground truth (e.g. ad-hoc demo ids) are dropped and counted."""
    joined = decisions.join(truth.select("transaction_id", "is_fraud"), on="transaction_id", how="left")
    known = joined.filter(pl.col("is_fraud").is_not_null())
    return known, len(joined) - len(known)


def _label_payload(row: dict[str, Any]) -> dict[str, Any]:
    return {"transaction_id": row["transaction_id"], "is_fraud": bool(row["label_is_fraud"]),
            "source": row["source"], "label_time": row["label_time"].isoformat()}


def post_label(client: httpx.Client, payload: dict[str, Any], sleep=time.sleep) -> tuple[str, str | None]:
    """POST one label. Returns (outcome, error code). Retries 429 and 503, which are transient by design."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        r = client.post("/v1/labels", json=payload)
        if r.status_code == 201:
            return "created", None
        if r.status_code == 200:
            return "replayed", None
        code = None
        try:
            code = r.json().get("error", {}).get("code")
        except ValueError:
            pass
        if r.status_code in (429, 503) and attempt < MAX_ATTEMPTS:
            sleep(min(float(r.headers.get("Retry-After", 1)), 10.0))
            continue
        if r.status_code == 404:
            return "not_found", code
        if r.status_code == 409:
            return "conflict", code
        if r.status_code == 422:
            return "rejected", code
        return "error", f"http_{r.status_code}" if code is None else code
    return "error", "retries_exhausted"


def send_due_labels(client: httpx.Client, due: pl.DataFrame, sleep=time.sleep) -> dict[str, Any]:
    outcomes: Counter[str] = Counter()
    codes: Counter[str] = Counter()
    for row in due.iter_rows(named=True):
        outcome, code = post_label(client, _label_payload(row), sleep)
        outcomes[outcome] += 1
        if code and outcome not in ("created", "replayed"):
            codes[code] += 1
    return {"attempted": len(due), **{k: outcomes.get(k, 0) for k in
                                      ("created", "replayed", "not_found", "conflict", "rejected", "error")},
            "error_codes": dict(codes)}


def run(dataset: str, *, sessions: sessionmaker[Session], truth: pl.DataFrame, client: httpx.Client | None,
        epoch: datetime, cfg: LabelConfig | None = None, from_step: int | None = None, to_step: int | None = None,
        as_of_step: int | None = None, dry_run: bool = False, sleep=time.sleep) -> dict[str, Any]:
    """Plan and deliver labels for API-scored payments. ``client`` may be None only for a dry run."""
    cfg = cfg or LabelConfig.load(dataset)
    with session_scope(sessions) as session:
        decisions = read_decisions(session, from_step, to_step)
        latest = latest_stored_step(session)
    as_of_step = as_of_step if as_of_step is not None else latest
    if as_of_step is None or len(decisions) == 0:
        return {"dataset": dataset, "payments_scored": 0, "note": "no API-scored payments in range",
                "as_of_step": as_of_step}
    payments, no_truth = attach_truth(decisions, truth)
    plan = plan_labels(payments, cfg)
    as_of = as_of_time(epoch, as_of_step)
    due = due_by(plan, as_of)
    report: dict[str, Any] = {
        "dataset": dataset, "seed": cfg.seed, "payments_scored": len(decisions), "no_ground_truth": no_truth,
        "step_range": [int(decisions["step"].min()), int(decisions["step"].max())], "as_of_step": as_of_step,
        "decisions": {d: int((payments["decision"] == d).sum()) for d in ("APPROVE", "REVIEW", "DECLINE")},
        "plan": summarize(plan, as_of), "dry_run": dry_run,
    }
    if dry_run:
        return report
    if client is None:
        raise ValueError("a client is required unless dry_run")
    due_rows = due.join(payments.select("transaction_id", "event_time"), on="transaction_id")
    report["delivery"] = send_due_labels(client, due_rows, sleep)
    logger.info("labels delivered: %s", report["delivery"])
    return report
