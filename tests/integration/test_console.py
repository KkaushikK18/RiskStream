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
    tid = next(e["transaction_id"] for e in first if e["kind"] == "broker_acknowledged")
    lifecycle = f"{path}/transactions/{tid}/lifecycle"
    pending = client.get(lifecycle).raise_for_status().json()
    assert pending["trace"] is None
    assert [e["kind"] for e in pending["checkpoints"]] == ["queued_for_broker", "broker_acknowledged"]
    assert len({e["attempt_id"] for e in pending["checkpoints"]}) == 1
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
    scored = client.get(lifecycle).raise_for_status().json()
    assert scored["trace"]["stages"][-1]["status"] == "pending"
    assert scored["trace"]["origin"] == "worker_reported"
    assert "is_fraud" not in str(scored)
    assert OutboxRelay(postgres_engine, FakeProducer(fail_all=True), cfg).publish_batch()["failed"] == 32
    delayed = client.get(lifecycle).raise_for_status().json()
    assert delayed["trace"]["stages"][-1]["status"] == "retry_pending"
    assert OutboxRelay(postgres_engine, prod, cfg).publish_batch()["published"] == 32
    recovered = client.get(lifecycle).raise_for_status().json()
    reference = client.get(f"/v1/ieee-cis/transactions/{tid}/timeline?scenario_id={sid}",
                           headers={"X-API-Key": key}).raise_for_status().json()
    assert recovered["trace"] == reference
    assert reference["stages"][-1]["status"] == "completed"
    assert [e["kind"] for e in recovered["checkpoints"]][-2:] == ["relay_retry_pending", "outbox_published"]
    finished = client.get(path).raise_for_status().json()
    assert finished["state"] == "completed"
    assert finished["counters"] == dict(published=32, committed=32, duplicates=1, relayed=32, relay_failures=32)
    dashboard = client.get(path + "/overview").raise_for_status().json()
    assert dashboard["job"] == finished
    assert sum(dashboard["totals"].values()) == sum(dashboard["bins"]) == 32
    assert len({e["transaction_id"] for e in dashboard["recent"]}) == 32
    clock = client.post(f"/v1/ieee-cis/scenarios/{sid}/clock", headers={"X-API-Key": key},
                        json=dict(split="val", count=32, elapsed_s=90*86400)).raise_for_status().json()
    frozen = client.get(lifecycle).raise_for_status().json()
    lab = client.get(lifecycle.removesuffix("lifecycle") + "policy-lab?review=0.10").raise_for_status().json()
    assert lab["size"] == 32 and "is_fraud" not in str(lab)
    assert client.get(lifecycle).json() == frozen
    assert client.get(f"/v1/ieee-cis/scenarios/{sid}/clock", headers={"X-API-Key": key}).json() == clock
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

    for event in rows:
        if event["kind"] == "outcome_received":
            released = client.get(f"{path}/transactions/{event['transaction_id']}/lifecycle").json()
            assert released["trace"]["stages"][-1]["details"]["is_fraud"] == event["details"]["is_fraud"]
            break

    single = {"split": "val", "offset": 746, "count": 1, "rate": 1}
    preview = "/v1/console/preview"
    info = client.post(preview, headers=headers, json=single).raise_for_status().json()
    assert info["transaction_id"] == "ieee_3405305"
    assert info["amount"] == pytest.approx(134.95)
    assert set(info) == {"size", "transaction_id", "amount", "event_time_s", "last_offset"}
    for endpoint in (preview, root):
        bad = client.post(endpoint, headers=headers | {"Idempotency-Key": "invalid-range"},
                          json=single | {"offset": info["size"]})
        assert bad.status_code == 422, bad.text
    headers["Idempotency-Key"] = "single-row"
    one = client.post(root, headers=headers, json=single).raise_for_status().json()
    single_path = root + "/" + one["scenario_id"]
    assert runner.tick()
    source = consumer(KAFKA, cfg, group, "console")
    source.subscribe([cfg.topic_ingested])
    run = ConsumerRunner(source, worker, DeadLetterPublisher(prod, cfg.topic_dlq, worker.name, group), cfg)
    assert run.run(max_messages=1, idle_exit_s=15)["applied"] == 1
    assert OutboxRelay(postgres_engine, prod, cfg).publish_batch()["published"] == 1
    before = client.get(single_path + "/overview").raise_for_status().json()
    assert before["job"]["state"] == "completed"
    original = before["recent"][0]
    assert original["transaction_id"] == info["transaction_id"]
    explain = single_path + "/transactions/" + info["transaction_id"] + "/explanation"
    response = client.get(explain, timeout=30).raise_for_status()
    assert response.headers["cache-control"] == "no-store"
    report = response.json()
    assert report["trace_id"] == original["trace_id"] and report["fingerprints_verified"]
    assert report["policy"]["decision"] == original["details"]["decision"]
    assert report["probability"] == original["details"]["fraud_probability"]
    assert "is_fraud" not in response.text and "fields" not in report
    impacts = [d["contribution"] for d in report["contributions"]]
    assert min(impacts) < 0 < max(impacts) and len(impacts) == 407
    assert sum(impacts) + report["baseline"] == pytest.approx(report["raw_margin"], abs=1e-6)
    assert client.get(single_path + "/overview").json() == before
    retry = single_path + "/transactions/" + info["transaction_id"] + "/retry"
    for _ in range(2):
        assert client.post(retry, headers=headers).raise_for_status().json() == original["details"]
    after = client.get(single_path + "/overview").raise_for_status().json()
    assert after["job"]["counters"] == dict(published=1, committed=1, relayed=1, duplicates=1, relay_failures=0)
    history = client.get(retry.removesuffix("retry") + "lifecycle").raise_for_status().json()
    assert history["retry_count"] == len(history["trace"]["retries"]) == 1
    assert history["trace"]["retries"][0][-1]["stage_id"] == "original_returned"
    assert history["trace_id"] == original["trace_id"]
    assert client.get(explain, timeout=30).raise_for_status().json() == report
    assert before["totals"] == after["totals"]
    assert client.post(single_path + "/transactions/another/retry", headers=headers).status_code == 409
    assert client.post(retry, headers=headers | {"X-IEEE-Delivery": "fake"}).status_code == 422
    assert OutboxRelay(postgres_engine, prod, cfg).publish_batch()["published"] == 0


def test_policy_lab_demo(live_api, broker_env, postgres_engine):  # noqa: F811
    """Replay the actual validation cohort and reproduce the nine capstone scenarios."""
    client, key, _, settings = live_api
    cfg, _, tag = broker_env
    sessions = session_factory(postgres_engine)
    with sessions.begin() as s:
        code = issue(s, "policy-lab", False, "demo-analyst")
    origin = {"Origin": str(client.base_url).rstrip("/")}
    login = client.post("/v1/console/session", headers=origin, json={"code": code}).raise_for_status()
    headers = origin | {"X-CSRF-Token": login.json()["csrf"], "Idempotency-Key": "demo-cohort"}
    root = "/v1/console/scenarios"
    body = {"split": "val", "count": 1024, "rate": 50}
    job = client.post(root, json=body, headers=headers).raise_for_status().json()
    path = root + "/" + job["scenario_id"]
    prod = producer(KAFKA, cfg, "policy-demo")
    runner = Runner(sessions, prod, cfg.topic_ingested)
    until = time.monotonic() + 120
    while client.get(path).json()["state"] != "draining":
        assert time.monotonic() < until
        if not runner.tick():
            time.sleep(.05)
    group = "policy-" + tag
    source = consumer(KAFKA, cfg, group, "policy-demo")
    source.subscribe([cfg.topic_ingested])
    worker = IEEEScoringProcessor(client, key)
    run = ConsumerRunner(source, worker, DeadLetterPublisher(prod, cfg.topic_dlq, worker.name, group), cfg)
    assert run.run(max_messages=1024, idle_exit_s=15) == {"applied": 1024}
    relay = OutboxRelay(postgres_engine, prod, cfg)
    while relay.publish_batch()["published"]:
        pass
    before = client.get(path + "/overview").raise_for_status().json()
    assert before["job"]["state"] == "completed"
    assert (before["job"]["split"], before["job"]["offset"], before["job"]["count"]) == ("val", 0, 1024)
    assert before["job"]["counters"]["relayed"] == 1024
    target = path + "/transactions/ieee_3405305"
    trace = client.get(target + "/lifecycle").raise_for_status().json()
    expected = {0.05: 100, 0.10: 52, None: 24, 0.20: 11, 0.25: 5, 0.30: 4, 0.35: 2, 0.40: 0, 0.43: 0}
    for cutoff, count in expected.items():
        params = {} if cutoff is None else {"review": cutoff}
        result = client.get(target + "/policy-lab", params=params).raise_for_status().json()
        assert result["size"] == 1024 and not result["partial"]
        assert result["original"]["counts"] == before["totals"]
        assert result["proposed"]["counts"]["REVIEW"] == count
        assert result["payment"]["original"] == "REVIEW"
        assert result["payment"]["proposed"] == ("APPROVE" if cutoff in (0.40, 0.43) else "REVIEW")
        assert result["proposed"]["overflow"] == max(0, count - 30)
        assert result["identity"]["policy_version"] == trace["trace"]["prediction"]["policy_version"]
        assert "is_fraud" not in str(result)
    assert client.get(path + "/overview").json() == before
    queue = client.get(path + "/cases").raise_for_status().json()
    assert len(queue["items"]) == 24
    assert "ieee_3405305" in {i["transaction_id"] for i in queue["items"]}
    case = path + "/cases/ieee_3405305"
    for rev, action in enumerate(["claim", "note", "resolve", "reopen"]):
        payload = dict(revision=rev, action=action, note="Review recorded evidence")
        if action == "resolve":
            payload["resolution"] = "inconclusive"
        updated = client.post(case, headers=headers, json=payload).raise_for_status().json()
        assert updated["revision"] == rev + 1
        assert client.post(case, headers=headers, json=payload).status_code == 409
    assert client.get(case).json()["history"][2]["resolution"] == "inconclusive"
    assert client.get(path + "/overview").json() == before
    assert client.get(target + "/lifecycle").json() == trace

    clock = path + "/clock"
    assert client.get(clock).raise_for_status().json()["elapsed_s"] is None
    for seconds, expected_count in [(0, 7), (3600, 8), (7200, 9)]:
        move = {"elapsed_s": seconds, "reason": "Demonstrate delayed observation"}
        result = client.post(clock, headers=headers, json=move).raise_for_status().json()
        assert result["observed"] == expected_count
        state = client.get(clock).raise_for_status().json()
        early = client.get(path + "/performance").raise_for_status().json()
        assert early["overall"]["matured"] == 0 and early["overall"]["observed"]["cost"] is None
        assert early["labels"]["released"] == expected_count
        assert state["observed"] == expected_count and state["elapsed_s"] == seconds
        stages = client.get(target + "/lifecycle").raise_for_status().json()["trace"]["stages"]
        outcomes = [e for e in stages if e["stage_id"] == "outcome_received"]
        if seconds < 7200:
            assert not outcomes
        else:
            assert len(outcomes) == 1 and outcomes[0]["details"]["is_fraud"] is True
    drift_path = path + "/performance?view=drift&transaction_id=ieee_3405305&role=champion"
    response = client.get(drift_path, timeout=30).raise_for_status()
    assert response.headers["cache-control"] == "no-store"
    drift = response.json()
    assert drift["payments"] == 1024 and drift["drift"]["evaluated"]
    assert drift["drift"]["reference_rows"] == drift["drift"]["rows"] == 500
    assert drift["drift"]["features_drifted"] > 0 and drift["drift"]["score"]["status"] == "stable"
    assert drift["retraining"] == {"mode": "offline", "investigate_drift": True}
    assert all(k not in response.text for k in ("is_fraud", "oracle", "label_time", "mlflow_run_id"))
    assert client.post(clock, headers=headers, json=move).json() == result
    assert client.post(clock, headers=headers, json=move | {"elapsed_s": 3600}).status_code == 409
    assert client.get(clock).json() == state
    assert client.get(case).json() == updated
    assert client.get(path + "/overview").json()["totals"] == before["totals"]

    # A fresh app and session must recover the clock from PostgreSQL alone.
    from tests.integration.test_ieee_pipeline import serve

    with serve(settings, postgres_engine, key) as (fresh, _, model):
        with sessions.begin() as s:
            code = issue(s, "policy-lab", False)
        origin = {"Origin": str(fresh.base_url).rstrip("/")}
        login = fresh.post("/v1/console/session", headers=origin, json={"code": code}).raise_for_status()
        headers = origin | {"X-CSRF-Token": login.json()["csrf"]}
        assert fresh.get(clock).raise_for_status().json() == state
        assert fresh.post(clock, headers=headers, json=move | {"elapsed_s": 0}).status_code == 409
        for seconds in (86400, 2592000):
            later = fresh.post(clock, headers=headers, json=move | {"elapsed_s": seconds}).raise_for_status()
            assert later.json()["observed"] >= state["observed"]
        assert later.json()["observed"] == 32
        assert len(fresh.get(clock).json()["history"]) == 5
        performance = fresh.get(path + "/performance").raise_for_status().json()
        assert fresh.get(path + "/performance?transaction_id=ieee_3405305&role=champion").json() == performance
        assert fresh.get(drift_path, timeout=30).json()["drift"] == drift["drift"]
        reconcile_performance(performance, sessions, model, drift["drift"])
        if os.getenv("RISKSTREAM_BROWSER_TEST") == "1":
            from tests.integration.console_browser import exercise_console

            exercise_console(str(fresh.base_url).rstrip("/"), sessions, job["scenario_id"])


def reconcile_performance(data, sessions, model, shifts):
    from datetime import datetime, timedelta

    import numpy as np
    import polars as pl
    from sqlalchemy import text

    from riskstream.config import AppConfig
    from riskstream.features.ieee_cis import features_dir
    from riskstream.labels.process import LabelConfig, plan_labels
    from riskstream.models.evaluation import CostMatrix
    from riskstream.monitoring.performance import weekly_report
    from riskstream.monitoring.performance_sources import ieee_event_time

    now = datetime.fromisoformat(data["as_of"])
    with sessions() as s:
        rows = s.execute(text("""
            SELECT r.result->>'decision', count(*), count(*) FILTER (WHERE o.is_fraud),
                   count(*) FILTER (WHERE NOT o.is_fraud), count(*) FILTER (WHERE o.score_id IS NULL)
            FROM ieee_replay_scores r LEFT JOIN ieee_outcomes o ON o.score_id=r.id AND o.label_time<=:at
            WHERE r.scenario_id=:sid GROUP BY 1
        """), {"at": now, "sid": data["scenario_id"]}).all()
    assert data["by_decision"] == {d: dict(matured=n, fraud=f, legitimate=legit, unknown=u)
                                    for d, n, f, legit, u in rows}
    assert data["overall"]["matured"] == 1024 and data["labels"]["released"] == 32
    assert data["by_decision"]["DECLINE"]["unknown"] == 33
    epoch = AppConfig.load().simulation_epoch
    ref = pl.read_parquet(features_dir() / "val.parquet", n_rows=1024)
    prob = model.bundle.predict_proba(ref.select(model.feature_names).to_numpy().astype(np.float32))
    from riskstream.monitoring.drift import window_report

    def window(start):
        scores = prob[start:start+500]
        return dict(features=ref.select(model.feature_names).slice(start, 500), probability=scores,
                    decision=np.array([model.policy.decide(p).decision for p in scores]))

    check = window_report(window(0), window(524), sorted(model.feature_names))
    assert shifts["score"] == check["score"] and shifts["decision_mix"] == check["decision_mix"]
    assert shifts["top_features"][:15] == check["top_features"]
    offline = ref.select("transaction_id", "amount", "is_fraud",
                         ieee_event_time(pl.col("event_time_s"), epoch)).with_columns(
        pl.Series("probability", prob), pl.Series("decision", [model.policy.decide(p).decision for p in prob]))
    labels = plan_labels(offline, LabelConfig.load("ieee_cis"))
    offline = offline.with_columns(labels["label_time"], labels["label_is_fraud"])
    expected = weekly_report(offline, epoch=epoch, as_of=now, maturity=timedelta(hours=720),
                             cost_matrix=CostMatrix.from_config(dataset="ieee_cis"),
                             review_limit=model.policy.review_queue_limit)
    assert data["overall"]["observed"] == expected["overall"]["observed"]
    assert [w["observed"] for w in data["weeks"]] == [w["observed"] for w in expected["weeks"]]
