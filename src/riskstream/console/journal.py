"""One ordered journal per replay. Writers hold the job lock until commit."""

import hashlib
from uuid import uuid4

from riskstream.api.errors import AppError
from riskstream.storage.database import utc, utcnow
from riskstream.storage.models import ConsoleEvent, ConsoleItem, ConsoleJob


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def scoped(s, scenario, owner, lock=False):
    job = s.get(ConsoleJob, scenario, with_for_update=lock)
    if not job or job.owner != owner:
        raise AppError(404, "scenario_not_found", "Unknown scenario")
    return job


def snapshot(job):
    return dict(scenario_id=job.id, **job.spec, state=job.state, revision=job.revision, cursor=job.cursor,
                counters=job.counters, updated_at=utc(job.updated), error=job.error)


def emit(s, job, kind, tid=None, *, details=None, attempt=None, event_time_s=None, command=None):
    from riskstream.storage.repositories.ieee_replay import event_key

    job.cursor += 1
    job.updated = utcnow()
    payload = dict(schema_version=1, dataset="ieee_cis", scenario_id=job.id, cursor=job.cursor,
                   event_id=uuid4().hex, transaction_id=tid, trace_id=event_key(job.id, tid) if tid else None,
                   kind=kind, recorded_at=job.updated.isoformat(), event_time_s=event_time_s,
                   attempt_id=attempt, details=details or {}, state=job.state, revision=job.revision,
                   counters=job.counters)
    s.add(ConsoleEvent(scenario_id=job.id, cursor=job.cursor, command=command, payload=payload))


def progress(job, field, count=1):
    job.counters = job.counters | {field: job.counters[field] + count}
    if job.counters["published"] == job.spec["count"]:
        job.state = "completed" if job.counters["relayed"] == job.spec["count"] else "draining"


def decision(s, scenario, tid, request_digest, result, duplicate, attempt, event_time_s, *, command=None):
    if not scenario.startswith("cs_"):
        return
    job = s.get(ConsoleJob, scenario, with_for_update=True)
    if not job:
        return
    item = s.get(ConsoleItem, (scenario, tid))
    if not item or item.digest != request_digest:
        raise AppError(409, "scenario_conflict", "Payment does not match this replay")
    progress(job, "duplicates" if duplicate else "committed")
    fields = ("model_version", "policy_version", "fraud_probability", "decision", "role")
    emit(s, job, "duplicate" if duplicate else "decision_committed", tid, attempt=attempt, command=command,
         event_time_s=event_time_s, details={k: result[k] for k in fields})


def relay(s, deliveries):
    # All relays lock jobs in the same order, even if the outbox batches overlap.
    for scenario, payload, ok in sorted(deliveries, key=lambda d: d[0]):
        job = s.get(ConsoleJob, scenario, with_for_update=True)
        if job is None:
            continue
        progress(job, "relayed" if ok else "relay_failures")
        emit(s, job, "outbox_published" if ok else "relay_retry_pending", payload["source_transaction_id"],
             event_time_s=payload["event_time_s"], details={"outbox_event_id": payload["event_id"]})
        s.flush()
