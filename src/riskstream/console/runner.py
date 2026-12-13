"""Restartable IEEE producer. Broker IO never holds a database lock."""

from datetime import timedelta
from uuid import uuid4

import polars as pl
from sqlalchemy import select

from riskstream.console.journal import emit, progress
from riskstream.data.ieee_cis import load_split
from riskstream.storage.database import utcnow
from riskstream.storage.models import ConsoleItem, ConsoleJob
from riskstream.storage.repositories.ieee_replay import fingerprint
from riskstream.streaming.ieee_replay import payments, publish
from riskstream.streaming.schemas import TOPIC_IEEE_INGESTED


def validate_range(spec):
    size = load_split(spec["split"]).select(pl.len()).collect().item()
    if spec["offset"] + spec["count"] > size:
        raise ValueError(f"Split contains {size:,} rows. Reduce the offset or payment count.")
    return size


class Runner:
    def __init__(self, sessions, producer, topic=TOPIC_IEEE_INGESTED):
        self.sessions = sessions
        self.producer = producer
        self.topic = topic
        self.cache = None

    def tick(self):
        now = utcnow()
        token = uuid4().hex
        with self.sessions.begin() as s:
            job = s.scalar(select(ConsoleJob).where(ConsoleJob.state.in_(("queued", "running")),
                           ConsoleJob.available <= now).order_by(ConsoleJob.available, ConsoleJob.id)
                           .limit(1).with_for_update(skip_locked=True))
            if job is None:
                return False
            job.lease = token
            job.available = now + timedelta(seconds=90)
            if job.state == "queued":
                job.state = "running"
                emit(s, job, "running")
            scenario, spec, sent = job.id, job.spec, job.counters["published"]

        count = min(spec["count"] - sent, max(1, spec["rate"] // 4))
        ids = []
        failure = None
        try:
            if self.cache is None or self.cache[:2] != (scenario, sent):
                stream = iter(payments(scenario, spec["split"], spec["offset"] + sent, spec["count"] - sent))
            else:
                stream = self.cache[2]
            self.cache = None
            batch = [next(stream) for _ in range(count)]
            with self.sessions.begin() as s:
                job = s.get(ConsoleJob, scenario, with_for_update=True)
                if job.lease != token or job.state != "running":
                    return True
                for p in batch:
                    existing = s.get(ConsoleItem, (scenario, p.transaction_id))
                    sha = fingerprint(p.fields)
                    if existing and existing.digest != sha:
                        raise ValueError("Replay source changed")
                    if not existing:
                        s.add(ConsoleItem(scenario_id=scenario, transaction_id=p.transaction_id, digest=sha))
                    ids.append(uuid4().hex)
                    emit(s, job, "queued_for_broker", p.transaction_id, attempt=ids[-1],
                         event_time_s=p.fields["event_time_s"])
            failure = "publish_failed"
            publish(batch, self.producer, None, self.topic, event_ids=iter(ids))
            failure = None
        except Exception:
            from riskstream.logging_config import get_logger

            get_logger(__name__).exception("Console replay failed for %s", scenario)
            failure = failure or "source_failed"

        with self.sessions.begin() as s:
            job = s.get(ConsoleJob, scenario, with_for_update=True)
            if job.lease != token:
                return True
            job.lease = None
            job.available = max(utcnow(), now + timedelta(seconds=count / spec["rate"]))
            if failure:
                job.error = failure
                job.state = "failed"
                job.revision += 1
                emit(s, job, "failed", details={"error": failure})
            else:
                self.cache = (scenario, sent + count, stream) if sent + count < spec["count"] else None
                for p, attempt in zip(batch, ids, strict=True):
                    progress(job, "published")
                    emit(s, job, "broker_acknowledged", p.transaction_id, attempt=attempt,
                         event_time_s=p.fields["event_time_s"])
        return True


def run(args):
    from riskstream.config import StreamingConfig, get_settings
    from riskstream.storage.database import create_db_engine, session_factory
    from riskstream.streaming.consumers import StopFlag
    from riskstream.streaming.kafka import producer

    cfg = get_settings()
    if not cfg.database_url or not cfg.kafka_bootstrap_servers:
        raise ValueError("DATABASE_URL and KAFKA_BOOTSTRAP_SERVERS required")
    engine = create_db_engine(cfg.database_url)
    prod = producer(cfg.kafka_bootstrap_servers, StreamingConfig.load(), "console-replay")
    runner = Runner(session_factory(engine), prod)
    stop = StopFlag()
    stop.install()
    try:
        while not stop:
            if not runner.tick():
                stop.wait(0.1)
    finally:
        prod.flush(10)
        engine.dispose()
    return 0
