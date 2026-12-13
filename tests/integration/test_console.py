"""Browser controls through a real loopback API, PostgreSQL, Redpanda and relay."""

import json
import os
import time

import pytest

from riskstream.console.access import issue
from riskstream.console.runner import Runner
from riskstream.storage.database import session_factory
from riskstream.streaming.consumers import ConsumerRunner, IEEEScoringProcessor
from riskstream.streaming.dead_letter import DeadLetterPublisher
from riskstream.streaming.ieee_replay import payments, publish
from riskstream.streaming.kafka import consumer, producer
from riskstream.streaming.outbox_relay import OutboxRelay
from tests.integration.test_ieee_pipeline import KAFKA, URL, broker_env, live_api, postgres_engine  # noqa: F401
from tests.streaming.fakes import FakeProducer

pytestmark = pytest.mark.skipif(not (KAFKA and URL and os.getenv("RISKSTREAM_TEST_IEEE") == "1"
                                      and os.getenv("RISKSTREAM_TEST_REDIS_URL")), reason="Disposable services required")


def test_browser_replay(live_api, broker_env, postgres_engine):  # noqa: F811
    client, key, _, _settings = live_api
    cfg, _, tag = broker_env
    sessions = session_factory(postgres_engine)
    with sessions.begin() as s:
        code = issue(s, "presenter", False)
    origin = {"Origin": str(client.base_url).rstrip("/")}
    login = client.post("/v1/console/session", headers=origin, json={"code": code}).raise_for_status()
    headers = origin | {"X-CSRF-Token": login.json()["csrf"], "Idempotency-Key": "first-request"}
    root = "/v1/console/scenarios"
    body = {"split": "val", "count": 32, "rate": 40}
    job = client.post(root, json=body, headers=headers).raise_for_status().json()
    sid = job["scenario_id"]
    path = f"{root}/{sid}"
    prod = producer(KAFKA, cfg, "console")
    runner = Runner(sessions, prod, cfg.topic_ingested)
    with client.stream("GET", path + "/events") as feed:
        feed.raise_for_status()
        lines = feed.iter_lines()
        assert next(lines).startswith("retry:")
        assert runner.tick()
        first = []
        for line in lines:
            if line.startswith("data: "):
                first.append(json.loads(line[6:]))
                if first[-1]["kind"] == "broker_acknowledged":
                    break
        assert first[0]["kind"] == "created"
    pause = client.post(path + "/pause", json={"revision": 1}, headers=headers).raise_for_status().json()
    assert pause["state"] == "paused" and pause["counters"]["published"] == 10
    assert not runner.tick()
    client.post(path + "/resume", json={"revision": 2},
                headers=headers | {"Idempotency-Key": "resume-001"}).raise_for_status()
    runner = Runner(sessions, prod, cfg.topic_ingested)
    until = time.monotonic() + 30
    while client.get(path).json()["state"] != "draining":
        assert time.monotonic() < until
        if not runner.tick():
            time.sleep(0.1)
    publish(payments(sid, "val", 0, 1), prod, None, cfg.topic_ingested)
    group = f"console-{tag}"
    source = consumer(KAFKA, cfg, group, "console")
    source.subscribe([cfg.topic_ingested])
    worker = IEEEScoringProcessor(client, key)
    consumer_runner = ConsumerRunner(source, worker, DeadLetterPublisher(prod, cfg.topic_dlq, worker.name, group), cfg)
    assert consumer_runner.run(max_messages=33, idle_exit_s=15) == {"applied": 32, "duplicate": 1}
    assert OutboxRelay(postgres_engine, FakeProducer(fail_all=True), cfg).publish_batch()["failed"] == 32
    assert OutboxRelay(postgres_engine, prod, cfg).publish_batch()["published"] == 32
    finished = client.get(path).raise_for_status().json()
    assert finished["state"] == "completed"
    assert finished["counters"] == dict(published=32, committed=32, duplicates=1, relayed=32, relay_failures=32)
    dashboard = client.get(path + "/overview").raise_for_status().json()
    assert dashboard["job"] == finished
    assert sum(dashboard["totals"].values()) == sum(dashboard["bins"]) == 32
    assert len({e["transaction_id"] for e in dashboard["recent"]}) == 32
    clock = client.post(f"/v1/ieee-cis/scenarios/{sid}/clock", headers={"X-API-Key": key},
                        json=dict(split="val", count=32, elapsed_s=90*86400)).raise_for_status().json()
    end = client.get(path).json()["cursor"]
    rows = first
    while rows[-1]["cursor"] < end:
        page = client.get(path + "/events?once=true", headers={"Last-Event-ID": str(rows[-1]["cursor"])})
        more = [json.loads(line[6:]) for line in page.text.splitlines() if line.startswith("data: ")]
        assert more
        rows.extend(more)
    assert [e["cursor"] for e in rows] == list(range(1, end + 1))
    assert len(set(e["event_id"] for e in rows)) == end
    assert all(e["scenario_id"] == sid for e in rows)
    assert sum(e["kind"] == "outcome_received" for e in rows) == clock["observed"]
    assert all("is_fraud" not in e["details"] for e in rows if e["kind"] != "outcome_received")
    assert len({e["trace_id"] for e in rows if e["kind"] == "decision_committed"}) == 32
