"""Process-level worker and relay crash probes against private run topics."""

import json
import os
import subprocess
import sys
import time
from collections import Counter
from dataclasses import asdict
from uuid import uuid4

import httpx
from confluent_kafka import Producer
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from loadtest.stack import PORT, database_name
from loadtest.stream import BROKER, RoutedProducer
from riskstream.config import StreamingConfig
from riskstream.features.online_store import RedisFeatureStore
from riskstream.storage.repositories.events import TOPIC_SCORED
from riskstream.streaming.consumers import ConsumerRunner, FeatureUpdateProcessor, ScoringProcessor
from riskstream.streaming.dead_letter import DeadLetterPublisher, original_value
from riskstream.streaming.kafka import consumer, group_lag, producer
from riskstream.streaming.outbox_relay import OutboxRelay
from riskstream.streaming.schemas import dumps

POISON = b"broken-json"
BASE = f"http://127.0.0.1:{PORT}"


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def consume(cfg, group, topic, processor, n):
    c = consumer(BROKER, cfg, group, group)
    c.subscribe([topic])
    dlq = DeadLetterPublisher(producer(BROKER, cfg, group + "dlq"), cfg.topic_dlq, processor.name, group)
    return ConsumerRunner(c, processor, dlq, cfg).run(max_messages=n, idle_exit_s=48)


class CrashAfterDecision(ScoringProcessor):
    def handle(self, msg):
        check(super().handle(msg) == "applied", "First worker did not commit")
        os._exit(73)  # before offset store or graceful consumer close


class CrashAfterFlush(RoutedProducer):
    def flush(self, timeout):
        check(not super().flush(timeout), "Relay did not drain")
        os._exit(74)  # transaction remains uncommitted


def run_process(stack, cfg, mode, n=1, bootstrap=BROKER):
    payload = json.dumps(
        dict(
            cfg=asdict(cfg),
            count=n,
            bootstrap=bootstrap,
            tag=stack.tag,
            key=stack.keys["scorer"],
            url=stack.owner_url,
        )
    )
    result = subprocess.run(
        [sys.executable, "-m", "loadtest.recovery_stream", mode],
        input=payload,
        text=True,
        timeout=75,
        stdout=subprocess.PIPE,
    )
    if mode == "resume":
        result.check_returncode()
        return json.loads(result.stdout)
    check(result.returncode == {"worker": 73, "relay": 74}[mode], f"{mode} did not reach crash point")


def child(mode, data):
    cfg = StreamingConfig(**data["cfg"])
    tag = data["tag"]
    check(
        cfg.namespace == "rs96." + tag
        and cfg.topic_scored == cfg.namespace + ".scored"
        and cfg.topic_ingested == cfg.namespace + ".ingested"
        and cfg.topic_dlq == cfg.namespace + ".dlq"
        and make_url(data["url"]).database == database_name(tag),
        "Non-test destination",
    )
    if mode == "worker":
        with httpx.Client(base_url=BASE, trust_env=False, timeout=10) as client:
            consume(
                cfg, cfg.namespace + ".worker", cfg.topic_ingested, CrashAfterDecision(client, data["key"]), 1
            )
    elif mode == "resume":
        with httpx.Client(base_url=BASE, trust_env=False, timeout=10) as client:
            counts = consume(
                cfg,
                cfg.namespace + ".worker",
                cfg.topic_ingested,
                ScoringProcessor(client, data["key"]),
                data["count"],
            )
            print(json.dumps(counts))
    elif mode == "relay":
        output = CrashAfterFlush(producer(data["bootstrap"], cfg, tag), TOPIC_SCORED, cfg.topic_scored)
        OutboxRelay(create_engine(data["url"]), output, cfg).publish_batch()


class Sink(FeatureUpdateProcessor):
    def __init__(self, store):
        super().__init__(store)
        self.seen = []

    def handle(self, msg):
        data = json.loads(msg.value())
        self.seen.append((data["transaction_id"], data["event_id"]))
        return super().handle(msg)


def stream_test(stack, engine, cfg, gate, bodies, report, limit):
    group = cfg.namespace + ".worker"
    source = producer(BROKER, cfg, group + ".input")

    def publish(messages):
        errors = []
        for value in messages:
            source.produce(
                cfg.topic_ingested,
                key=b"probe",
                value=value,
                on_delivery=lambda err, msg: errors.append(str(err)) if err else None,
            )
        check(not source.flush(10) and not errors, "Input delivery failed")

    def lag(topic, gid):
        return group_lag(BROKER, gid, topic)["total_lag"]

    messages = [dumps(dict(body, schema_version=1, event_id=uuid4().hex)) for body in bodies]
    publish(messages[:1])
    run_process(stack, cfg, "worker")
    stopped = time.monotonic()
    publish([messages[0], POISON, *messages[1:]])
    backlog = lag(cfg.topic_ingested, group)
    check(backlog == len(messages) + 2, "Backlog mismatch after worker crash")
    print("Worker stopped, queued", backlog, flush=True)
    start = time.monotonic()
    counts = run_process(stack, cfg, "resume", backlog)
    elapsed = round(time.monotonic() - start, 3)
    remaining = lag(cfg.topic_ingested, group)
    report["worker"] = dict(
        crash_to_zero_lag_s=round(time.monotonic() - stopped, 3),
        includes_process_start=True,
        backlog=backlog,
        after=remaining,
        counts=counts,
        restart_to_drain_s=elapsed,
        target_s=limit,
        met=elapsed <= limit,
        session_timeout_ms=cfg.session_timeout_ms,
    )
    check(
        not remaining and counts == dict(applied=len(messages) - 1, duplicate=2, dead_lettered=1),
        "Worker recovery mismatch",
    )
    reader = consumer(BROKER, cfg, group + ".audit", "audit")
    try:
        reader.subscribe([cfg.topic_dlq])
        msg = reader.poll(15)
        check(msg is not None and not msg.error(), "Missing dead letter")
        rec = json.loads(msg.value())
        check(
            original_value(rec) == POISON and rec["original_topic"] == cfg.topic_ingested, "Wrong dead letter"
        )
        report["poison"] = dict(original_preserved=True, offset=rec["original_offset"])
    finally:
        reader.close()
    # A private, unavailable bootstrap endpoint isolates broker connectivity loss to this relay.
    bootstrap = f"127.0.0.1:{gate.server_address[1]}"
    gate.offline = True
    offline = Producer({"bootstrap.servers": bootstrap, "message.timeout.ms": 1200, "log_level": 0})
    relay = OutboxRelay(
        engine, RoutedProducer(offline, TOPIC_SCORED, cfg.topic_scored), cfg, flush_timeout_s=5
    )
    pending = relay.backlog()[0]
    fault = relay.publish_batch()
    check(
        pending and fault == {"failed": pending, "published": 0} and relay.backlog()[0] == pending,
        "Lost outbox on outage",
    )
    gate.offline = False
    run_process(stack, cfg, "relay", bootstrap=bootstrap)
    check(
        relay.backlog()[0] == pending and lag(cfg.topic_scored, group + ".sink") == pending,
        "Crash boundary mismatch",
    )
    start = time.monotonic()
    relay = OutboxRelay(
        engine, RoutedProducer(producer(BROKER, cfg, group), TOPIC_SCORED, cfg.topic_scored), cfg
    )
    result = relay.publish_batch()
    report["relay"] = dict(
        offline=fault,
        pending_after_crash=pending,
        restarted=result,
        after=relay.backlog()[0],
        restart_to_publish_s=round(time.monotonic() - start, 3),
    )
    check(result["published"] == pending and not relay.backlog()[0], "Outbox did not drain")
    store = RedisFeatureStore.from_url(stack.redis_url, cfg, (24, 168))
    store.write_meta(bootstrap_completed_at_ms=int(time.time() * 1000), window_floor=0)
    sink = Sink(store)
    counts = consume(cfg, group + ".sink", cfg.topic_scored, sink, 2 * pending)
    with engine.connect() as conn:
        expected = [
            (row.payload["transaction_id"], row.event_id)
            for row in conn.execute(text("SELECT payload,event_id FROM outbox_events"))
        ]
    check(
        Counter(sink.seen) == Counter(expected * 2) and counts == dict(applied=pending, duplicate=pending),
        "Downstream event identities or deduplication failed",
    )
    report["sink"] = dict(counts=counts, lag=lag(cfg.topic_scored, group + ".sink"), identities_match=True)
    check(not report["sink"]["lag"], "Downstream lag")


if __name__ == "__main__":
    child(sys.argv[1], json.load(sys.stdin))
