"""Opt-in full replay check with the local IEEE artifacts and disposable integration services."""

import json
import os
import secrets
import socket
import threading
import time
from contextlib import contextmanager
from pathlib import Path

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
from riskstream.monitoring.resources import peak_rss_mb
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
from tests.streaming.fakes import FakeProducer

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
    with serve(settings, postgres_engine, key) as live:
        yield (*live, settings)


@contextmanager
def serve(settings, engine, key):
    app = create_app(settings, engine=engine)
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


@pytest.mark.parametrize("split,offset", [("val", 0), ("test", 10000)])
def test_ieee_round_trip(live_api, broker_env, postgres_engine, split, offset):  # noqa: F811
    cfg, _, tag = broker_env
    client, key, model, settings = live_api
    assert model is not None
    count = 1024
    prod = producer(KAFKA, cfg, "ieee-probe")
    report = publish(payments(tag, split, offset, count), prod, None, cfg.topic_ingested)
    assert report["acknowledged"] == count
    publish(payments(tag, split, offset, 1), prod, 10, cfg.topic_ingested)
    prod.produce(cfg.topic_ingested, key=b"bad", value=b"{}")
    assert prod.flush(10) == 0

    group = f"ieee-{tag}"
    source = consumer(KAFKA, cfg, group, "ieee-probe")
    source.subscribe([cfg.topic_ingested])
    latencies = []

    def measure(response):
        response.read()
        if response.status_code == 201:
            latencies.append(response.elapsed.total_seconds() * 1000)

    client.event_hooks["response"].append(measure)
    processor = IEEEScoringProcessor(client, key)
    runner = ConsumerRunner(source, processor, DeadLetterPublisher(prod, cfg.topic_dlq, processor.name, group), cfg)
    timer = threading.Timer(240, runner.stop.set)
    timer.start()
    try:
        counts = runner.run(max_messages=count + 2, idle_exit_s=15)
    finally:
        timer.cancel()
    assert counts == {"applied": count, "duplicate": 1, "dead_lettered": 1}
    assert dlq_count(cfg) == 1
    assert len(latencies) == count
    failed_relay = OutboxRelay(postgres_engine, FakeProducer(fail_all=True), cfg)
    backlog, _ = failed_relay.backlog()
    assert backlog == count
    failed = failed_relay.publish_batch()
    assert failed["failed"] == min(count, cfg.relay_batch_size) and not failed["published"]
    assert failed_relay.backlog()[0] == count
    with Session(postgres_engine) as session:
        failed_id = session.scalar(select(OutboxEventRow).filter_by(attempts=1)).payload["source_transaction_id"]
    failed_url = f"/v1/ieee-cis/transactions/{failed_id}/timeline?scenario_id={tag}"
    headers = {"X-API-Key": key}
    pending = client.get(failed_url, headers=headers).raise_for_status().json()
    assert pending["stages"][-1]["status"] == "retry_pending"
    relay = OutboxRelay(postgres_engine, prod, cfg)
    published = 0
    while True:
        batch = relay.publish_batch()
        assert not batch["failed"]
        if not batch["published"]:
            break
        published += batch["published"]
    assert published == count and relay.backlog()[0] == 0
    recovered = client.get(failed_url, headers=headers).raise_for_status().json()
    assert recovered["prediction"] == pending["prediction"]
    assert recovered["stages"][-1]["details"]["attempts"] == 2
    assert recovered["stages"][-1]["status"] == "completed"

    reference = pl.scan_parquet(features_dir() / f"{split}.parquet").select(
        "transaction_id", *model.feature_names).slice(offset, count).collect()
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
    batch = {"split": split, "offset": offset, "count": count}
    assert client.post(clock, json=batch | {"count": count + 1}, headers=headers).status_code == 409
    assert client.get(clock, headers=headers).status_code == 404
    start = client.post(clock, json=batch, headers=headers).raise_for_status().json()
    monitor = clock.replace("/clock", "/monitoring")
    early = client.get(monitor, headers=headers).raise_for_status().json()
    assert early["labels"]["released"] == start["observed"]
    assert early["overall"]["matured"] == 0
    mature = batch | {"elapsed_s": 90 * 86400}
    end = client.post(clock, json=mature, headers=headers).raise_for_status().json()
    assert end["observed"] > start["observed"]
    assert client.post(clock, json=mature, headers=headers).json() == end
    assert client.post(clock, json=batch, headers=headers).status_code == 409
    assert client.get(clock, headers=headers).json() == end

    report = client.get(monitor, headers=headers).raise_for_status().json()
    assert report["overall"]["matured"] == count
    assert report["labels"]["released"] == end["observed"]
    assert report["drift"]["evaluated"] and report["drift"] == early["drift"]
    assert "oracle" not in str(report) and "is_fraud" not in str(report)
    assert report["overall"]["decisions"]["REVIEW"] == sum(results[i].decision == "REVIEW" for i in ids)

    # Rebuild the historical reference independently of the API and its outcome tables.
    from datetime import datetime, timedelta

    from riskstream.config import AppConfig
    from riskstream.labels.process import LabelConfig, plan_labels
    from riskstream.models.evaluation import CostMatrix
    from riskstream.monitoring.performance import weekly_report
    from riskstream.monitoring.performance_sources import ieee_event_time

    epoch = AppConfig.load().simulation_epoch
    offline = pl.scan_parquet(features_dir() / f"{split}.parquet").select(
        "transaction_id", "event_time_s", "amount", "is_fraud").slice(offset, count).collect().with_columns(
        ieee_event_time(pl.col("event_time_s"), epoch), pl.Series("probability", probabilities),
        pl.Series("decision", [model.policy.decide(p).decision for p in probabilities]))
    labels = plan_labels(offline, LabelConfig.load("ieee_cis"))
    offline = offline.with_columns(labels["label_time"], labels["label_is_fraud"])
    expected = weekly_report(offline, epoch=epoch, as_of=datetime.fromisoformat(end["as_of"]),
                             maturity=timedelta(hours=720), cost_matrix=CostMatrix.from_config(dataset="ieee_cis"),
                             review_limit=model.policy.review_queue_limit)
    assert report["overall"]["observed"] == expected["overall"]["observed"]
    assert report["overall"]["review_limit"] == expected["overall"]["review_limit"]
    assert report["overall"]["review_share"] == expected["overall"]["review_share"]
    assert report["labels"]["released"] == labels["label_time"].count()

    for tid in ids:
        assert results[tid].trace_id == ieee_replay.event_key(tag, tid)
    released = labels.filter(pl.col("label_time") > datetime.fromisoformat(start["as_of"]))
    assert released.height
    target = released.row(0, named=True)
    tid = target["transaction_id"]
    timeline = client.get(f"/v1/ieee-cis/transactions/{tid}/timeline?scenario_id={tag}",
                          headers=headers).raise_for_status().json()
    assert timeline["trace_id"] == results[tid].trace_id
    outcome = timeline["stages"][-1]
    assert outcome["stage_id"] == "outcome_received"
    assert outcome["details"]["is_fraud"] == target["label_is_fraud"]
    assert datetime.fromisoformat(outcome["details"]["label_time"]) == target["label_time"]
    assert client.get(monitor, params={"transaction_id": tid}, headers=headers).json() == report

    # A fresh API instance has no request history. All state must be reconstructible from storage.
    with serve(settings, postgres_engine, key) as (fresh, _, _model):
        assert fresh.get(clock, headers=headers).raise_for_status().json() == end
        assert fresh.get(monitor, headers=headers).raise_for_status().json() == report
        assert fresh.get(f"/v1/ieee-cis/transactions/{tid}/timeline?scenario_id={tag}",
                         headers=headers).raise_for_status().json() == timeline

    if directory := os.getenv("RISKSTREAM_VALIDATION_DIR"):
        evidence = {
            "split": split, "offset": offset, "count": count, "features": len(model.feature_names),
            "model": report["model_version"], "policy": report["policy_version"],
            "http_ms": dict(zip(["p50", "p95", "p99"], np.percentile(latencies, [50, 95, 99]).tolist(), strict=True)),
            "process_peak_mb": peak_rss_mb(), "delivery": counts, "held_backlog": backlog,
            "failed_attempts": failed["failed"], "remaining": relay.backlog()[0],
            "initial_labels": start["observed"], "final_labels": end["observed"],
            "decisions": report["overall"]["decisions"], "observed": report["overall"]["observed"],
            "drifted_features": report["drift"]["features_drifted"], "score": report["drift"]["score"],
        }
        path = Path(directory) / f"{split}-{offset}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(evidence, indent=2, allow_nan=False), encoding="utf-8")
