"""Opt-in full replay check with the local IEEE artifacts and disposable integration services."""

import os
import secrets
import socket
import threading
import time

import httpx
import numpy as np
import polars as pl
import pytest
import uvicorn
from sqlalchemy import select
from sqlalchemy.orm import Session

from riskstream.api.main import create_app
from riskstream.api.security import hash_key
from riskstream.config import Settings
from riskstream.features.ieee_cis import features_dir
from riskstream.storage.models import IEEEReplayRow, OutboxEventRow
from riskstream.storage.repositories import ieee_replay
from riskstream.streaming.consumers import ConsumerRunner, IEEEScoringProcessor
from riskstream.streaming.dead_letter import DeadLetterPublisher
from riskstream.streaming.ieee_replay import payments, publish
from riskstream.streaming.kafka import consumer, producer
from riskstream.streaming.outbox_relay import OutboxRelay
from riskstream.streaming.schemas import IEEEScored, parse
from scripts.audit_ieee_serving import POLICY, VERSION
from tests.integration.test_kafka_pipeline import KAFKA, dlq_count
from tests.integration.test_kafka_pipeline import env as broker_env  # noqa: F401
from tests.integration.test_postgres import URL
from tests.integration.test_postgres import pg_engine as postgres_engine  # noqa: F401

pytestmark = pytest.mark.skipif(
    not (URL and KAFKA and os.getenv("RISKSTREAM_TEST_REDIS_URL") and os.getenv("RISKSTREAM_TEST_IEEE") == "1"),
    reason="Needs disposable services and local IEEE-CIS validation artifacts",
)


@pytest.fixture
def live_api(postgres_engine, monkeypatch, broker_env):  # noqa: F811
    cfg, _, _ = broker_env
    monkeypatch.setattr(ieee_replay, "TOPIC_IEEE_SCORED", cfg.topic_scored)
    key = secrets.token_hex(24)
    settings = Settings(database_url=URL, redis_url=None, ieee_features_path=str(features_dir()),
                        ieee_model_bundle_path=f"models/candidates/{VERSION}", ieee_policy_path=str(POLICY),
                        api_keys=[dict(name="probe", roles=["scorer", "reader", "labeler"], sha256=hash_key(key))])
    app = create_app(settings, engine=postgres_engine)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 45
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.05)
            with httpx.Client(base_url=f"http://127.0.0.1:{sock.getsockname()[1]}", trust_env=False) as client:
                yield client, key, app.state.runtimes["ieee_cis"].model
        finally:
            server.should_exit = True
            thread.join(10)


def test_ieee_round_trip(live_api, broker_env, postgres_engine):  # noqa: F811
    cfg, _, tag = broker_env
    client, key, model = live_api
    assert model is not None
    count = 512
    prod = producer(KAFKA, cfg, "ieee-probe")
    report = publish(payments(tag, "val", 0, count), prod, None, cfg.topic_ingested)
    assert report["acknowledged"] == count
    publish(payments(tag, "val", 0, 1), prod, 10, cfg.topic_ingested)
    prod.produce(cfg.topic_ingested, key=b"bad", value=b"{}")
    assert prod.flush(10) == 0

    group = f"ieee-{tag}"
    source = consumer(KAFKA, cfg, group, "ieee-probe")
    source.subscribe([cfg.topic_ingested])
    processor = IEEEScoringProcessor(client, key)
    runner = ConsumerRunner(source, processor, DeadLetterPublisher(prod, cfg.topic_dlq, processor.name, group), cfg)
    timer = threading.Timer(120, runner.stop.set)
    timer.start()
    try:
        counts = runner.run(max_messages=count + 2, idle_exit_s=15)
    finally:
        timer.cancel()
    assert counts == {"applied": count, "duplicate": 1, "dead_lettered": 1}
    assert dlq_count(cfg) == 1
    relay = OutboxRelay(postgres_engine, prod, cfg)
    published = 0
    while True:
        batch = relay.publish_batch()
        assert not batch["failed"]
        if not batch["published"]:
            break
        published += batch["published"]
    assert published == count

    reference = pl.read_parquet(features_dir() / "val.parquet", columns=["transaction_id", *model.feature_names],
                                n_rows=count)
    matrix = reference.select(model.feature_names).to_numpy().astype(np.float32)
    probabilities = model.bundle.predict_proba(matrix)
    ids = reference["transaction_id"].to_list()
    trace = client.get(f"/v1/ieee-cis/transactions/{ids[0]}/timeline", params={"scenario_id": tag},
                       headers={"X-API-Key": key}).raise_for_status().json()
    assert trace["origin"] == "worker_reported" and len(trace["retries"]) == 1
    assert [stage["stage_id"] for stage in trace["stages"][:3]] == ["generated", "ingested", "received"]
    assert trace["stages"][4]["details"]["count"] == len(model.feature_names)
    assert trace["stages"][-1]["status"] == "completed" and trace["stages"][-1]["at"]
    with Session(postgres_engine) as session:
        records = {r.transaction_id: r for r in session.scalars(select(IEEEReplayRow))}
        outbox = {r.event_id: r.published_at for r in session.scalars(select(OutboxEventRow))}
        assert len(outbox) == len(records) == count and all(outbox.values())
        assert all("is_fraud" not in r.fields for r in records.values())
        actual = [[records[tid].features[name] for name in model.feature_names] for tid in ids]
        np.testing.assert_array_equal(np.asarray(actual, dtype=np.float32), matrix)

    sink = consumer(KAFKA, cfg, f"results-{tag}", "ieee-check")
    sink.subscribe([cfg.topic_scored])
    results = {}
    deadline = time.monotonic() + 30
    try:
        while len(results) < count and time.monotonic() < deadline:
            message = sink.poll(0.5)
            if message is None:
                continue
            assert not message.error()
            event = parse(IEEEScored, message.value())
            assert event.event_id in outbox and event.scenario_id == tag
            results[event.source_transaction_id] = event
    finally:
        sink.close()
    assert results[ids[0]].trace_id == trace["trace_id"]
    assert set(results) == set(ids)
    np.testing.assert_allclose([results[i].fraud_probability for i in ids], probabilities, rtol=0, atol=1e-12)
    assert [results[i].decision for i in ids] == [model.policy.decide(p).decision for p in probabilities]

    clock = f"/v1/ieee-cis/scenarios/{tag}/clock"
    headers = {"X-API-Key": key}
    batch = {"split": "val", "count": count}
    assert client.post(clock, json=batch | {"count": count + 1}, headers=headers).status_code == 409
    assert client.get(clock, headers=headers).status_code == 404
    start = client.post(clock, json=batch, headers=headers).raise_for_status().json()
    mature = batch | {"elapsed_s": 90 * 86400}
    end = client.post(clock, json=mature, headers=headers).raise_for_status().json()
    assert end["observed"] > start["observed"]
    assert client.post(clock, json=mature, headers=headers).json() == end
    assert client.post(clock, json=batch, headers=headers).status_code == 409
    assert client.get(clock, headers=headers).json() == end
