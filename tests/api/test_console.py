import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from riskstream.api.schemas.scoring import IEEEReplayRequest
from riskstream.console import runner
from riskstream.console.access import issue
from riskstream.console.runner import Runner
from riskstream.storage.database import utcnow
from riskstream.storage.models import ConsoleEvent, ConsoleJob
from tests.api.test_ieee_scoring import replay  # noqa: F401
from tests.streaming.fakes import FakeProducer

ROOT = "/v1/console"
JOBS = ROOT + "/scenarios"
ORIGIN = {"Origin": "https://testserver"}
SPEC = {"split": "val", "count": 2, "rate": 1}


def pair(client, owner="demo", viewer=False):
    with client.app.state.sessions.begin() as s:
        ticket = issue(s, owner, viewer)
    body = {"code": ticket}
    assert client.post(ROOT + "/session", json=body, headers={"Origin": "https://other"}).status_code == 403
    result = client.post(ROOT + "/session", json=body, headers=ORIGIN)
    assert result.status_code == 200, result.text
    assert "HttpOnly" in result.headers["set-cookie"] and "Secure" in result.headers["set-cookie"]
    assert client.post(ROOT + "/session", json=body, headers=ORIGIN).status_code == 401
    return ORIGIN | {"X-CSRF-Token": result.json()["csrf"], "Idempotency-Key": "test-create"}


@pytest.fixture
def console(client, monkeypatch):
    client.base_url = "https://testserver"
    client.app.state.runtimes["ieee_cis"] = SimpleNamespace(model=True)
    monkeypatch.setattr("riskstream.api.routes.console.validate_range", lambda spec: None)

    def payments(scenario, split, offset, count):
        for i in range(offset, offset + count):
            yield IEEEReplayRequest(scenario_id=scenario, transaction_id=f"p{i}", fields={"event_time_s": 86400+i})

    monkeypatch.setattr(runner, "payments", payments)
    return client


def test_session_and_scope(console):
    c = console
    assert c.get("/console").status_code == 200
    assert c.get(JOBS).status_code == 401
    h = pair(c)
    assert c.post(JOBS, json=SPEC, headers=ORIGIN).status_code == 403
    assert c.post(JOBS, json=SPEC, headers=h | {"Origin": "https://other"}).status_code == 403
    sid = c.post(JOBS, json=SPEC, headers=h).json()["scenario_id"]
    h = pair(c, viewer=True)
    assert c.get(JOBS).json()[0]["scenario_id"] == sid
    assert c.post(JOBS, json=SPEC, headers=h).status_code == 403
    assert c.post(f"{JOBS}/{sid}/pause", json={"revision": 1}, headers=h).status_code == 403
    overview = f"{JOBS}/{sid}/overview"
    assert c.get(overview).json()["bins"] == [0] * 10
    h = pair(c, "different")
    assert c.get(overview).status_code == 404
    assert not c.get(JOBS).json()
    assert c.get(f"{JOBS}/{sid}").status_code == 404
    assert c.get(f"{JOBS}/{sid}/events?once=true").status_code == 404
    assert c.delete(ROOT + "/session", headers=h).status_code == 204
    assert c.get(overview).status_code == 401


def test_overview_excludes_retries_and_bounds_activity(console):
    from riskstream.console.journal import emit, progress

    c = console
    headers = pair(c)
    sid = c.post(JOBS, json=SPEC | {"count": 102}, headers=headers).json()["scenario_id"]
    with c.app.state.sessions.begin() as s:
        job = s.get(ConsoleJob, sid)
        for i, probability in enumerate([0.0] * 100 + [0.1, 1.0]):
            progress(job, "committed")
            emit(s, job, "decision_committed", str(i), details={
                "decision": "DECLINE" if i == 101 else "APPROVE", "fraud_probability": probability})
        progress(job, "duplicates")
        emit(s, job, "duplicate", "101")
        emit(s, job, "outcome_received", "100", details={"is_fraud": True})
    response = c.get(f"{JOBS}/{sid}/overview")
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["totals"] == {"APPROVE": 101, "DECLINE": 1, "REVIEW": 0}
    assert data["bins"] == [100, 1, 0, 0, 0, 0, 0, 0, 0, 1]
    assert [e["transaction_id"] for e in data["recent"]] == [str(i) for i in range(101, 1, -1)]
    assert "is_fraud" not in response.text


def test_idempotency_cursor_and_control(console):
    c = console
    h = pair(c)
    for bad in ({"rate": 0}, {"rate": 51}, {"count": 10001}, {"split": "train"}, {"is_fraud": True}):
        assert c.post(JOBS, json=SPEC | bad, headers=h).status_code == 422
    job = c.post(JOBS, json=SPEC, headers=h).json()
    assert c.post(JOBS, json=SPEC, headers=h).json() == job
    assert c.post(JOBS, json=SPEC | {"count": 3}, headers=h).status_code == 409
    path = JOBS + "/" + job["scenario_id"]
    pause = c.post(path + "/pause", json={"revision": 1}, headers=h).json()
    assert pause["state"] == "paused" and pause["revision"] == 2
    assert c.post(path + "/pause", json={"revision": 1}, headers=h).json() == pause
    assert c.post(path + "/resume", json={"revision": 2}, headers=h).status_code == 409
    h["Idempotency-Key"] = "test-resume"
    assert c.post(path + "/resume", json={"revision": 1}, headers=h).status_code == 409
    assert c.post(path + "/resume", json={"revision": 2}, headers=h).status_code == 200
    events = path + "/events?once=true"
    assert c.get(events + "&after=4").status_code == 409
    result = c.get(events, headers={"Last-Event-ID": "2"})
    assert result.headers["content-type"].startswith("text/event-stream")
    assert "id: 3" in result.text and "id: 2" not in result.text
    with c.app.state.sessions.begin() as s:
        s.delete(s.get(ConsoleEvent, (job["scenario_id"], 1)))
    assert c.get(events).status_code == 410


def test_restart_and_failed_ack(console):
    c = console
    h = pair(c)
    job = c.post(JOBS, json=SPEC, headers=h).json()
    sid = job["scenario_id"]
    path = JOBS + "/" + sid
    factory = c.app.state.sessions
    assert Runner(factory, FakeProducer(fail_all=True)).tick()
    failed = c.get(path).json()
    assert failed["state"] == "failed" and failed["counters"]["published"] == 0
    assert c.post(path + "/resume", json={"revision": failed["revision"]}, headers=h).status_code == 200
    prod = FakeProducer()
    assert Runner(factory, prod).tick()
    with factory.begin() as s:
        row = s.get(ConsoleJob, sid)
        row.lease = "dead"
        row.available = utcnow() + timedelta(seconds=60)
    assert not Runner(factory, prod).tick()
    with factory.begin() as s:
        s.get(ConsoleJob, sid).available = utcnow() - timedelta(seconds=1)
    assert Runner(factory, prod).tick()
    assert [json.loads(record[2])["payment"]["transaction_id"] for record in prod.sent] == ["p0", "p1"]
    assert c.get(path).json()["state"] == "draining"


def test_payment_simulator(console):
    c = console
    h = pair(c)
    path = ROOT + "/paysim"
    payment = dict(step=12, amount=4500, orig_balance_before=5000, type="TRANSFER",
                   orig_account_id="sender", dest_account_id="receiver", dest_type="CUSTOMER")
    assert c.post(path, json=payment, headers=ORIGIN).status_code == 403
    for invalid in [{"step": 0}, {"amount": -1}, {"dest_account_id": "sender"}, {"is_fraud": 1}]:
        assert c.post(path, json=payment | invalid, headers=h).status_code == 422
    first = c.post(path, json=payment, headers=h)
    assert first.status_code == 201, first.text
    again = c.post(path, json=payment, headers=h)
    assert again.status_code == 200 and again.json()["idempotent_replay"]
    assert again.json()["transaction_id"] == first.json()["transaction_id"]
    assert c.post(path, json=payment | {"amount": 2}, headers=h).status_code == 409
    assert c.get(JOBS).json() == []
    assert c.post(ROOT + "/preview", json=SPEC | {"fields": {}}, headers=h).status_code == 422
    assert c.post(ROOT + "/preview", json=SPEC | {"split": "train"}, headers=h).status_code == 422
    other = c.post(path, json=payment, headers=pair(c, "other"))
    assert other.status_code == 201 and other.json()["transaction_id"] != first.json()["transaction_id"]
    h = pair(c, viewer=True)
    assert c.post(path, json=payment, headers=h).status_code == 403
    assert c.post(ROOT + "/preview", json=SPEC, headers=h).status_code == 403
    assert c.post(JOBS + "/unknown/transactions/x/retry", headers=h).status_code == 403


def test_simulator_scope(console):
    c = console
    h = pair(c)
    sid = c.post(JOBS, json=SPEC, headers=h).json()["scenario_id"]
    retry = f"{JOBS}/{sid}/transactions/x/retry"
    assert c.post(retry, headers=h).status_code == 404
    assert c.post(retry, headers=pair(c, "other")).json()["error"]["code"] == "scenario_not_found"


def test_lifecycle_pending_and_scope(console):
    c = console
    h = pair(c)
    sid = c.post(JOBS, json=SPEC, headers=h).json()["scenario_id"]
    path = f"{JOBS}/{sid}/transactions/p0/lifecycle"
    assert c.get(path).status_code == 404
    assert Runner(c.app.state.sessions, FakeProducer(fail_all=True)).tick()
    pair(c, viewer=True)
    response = c.get(path)
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["state"] == "failed" and data["trace"] is None
    assert [e["kind"] for e in data["checkpoints"]] == ["queued_for_broker"]
    assert "details" not in data["checkpoints"][0]
    pair(c, "other")
    assert c.get(path).status_code == 404
    c.cookies.clear()
    assert c.get(path).status_code == 401


def test_lifecycle_legacy_release_and_limits(console, replay):  # noqa: F811
    from riskstream.api.timeline import RETRY
    from riskstream.console.journal import emit
    from riskstream.storage.models import (
        AuditEventRow,
        ConsoleItem,
        IEEEClockRow,
        IEEEOutcomeRow,
        IEEEReplayRow,
        OutboxEventRow,
    )
    from riskstream.storage.repositories.events import add_audit_event
    from riskstream.storage.repositories.ieee_replay import event_key, fingerprint
    from tests.api.conftest import auth

    c = console
    runtime, payment = replay
    c.app.state.runtimes["ieee_cis"] = runtime
    sid = c.post(JOBS, json=SPEC, headers=pair(c)).json()["scenario_id"]
    tid = payment["transaction_id"]
    key = event_key(sid, tid)
    path = f"{JOBS}/{sid}/transactions/{tid}/lifecycle"
    with c.app.state.sessions.begin() as s:
        s.add(ConsoleItem(scenario_id=sid, transaction_id=tid, digest=fingerprint(payment["fields"])))
    r = c.post("/v1/ieee-cis/score", json=payment | {"scenario_id": sid}, headers=auth())
    assert r.status_code == 201
    now = utcnow()
    with c.app.state.sessions.begin() as s:
        score = s.query(IEEEReplayRow).filter_by(scenario_id=sid).one()
        s.query(AuditEventRow).filter_by(subject=key).delete()
        s.query(OutboxEventRow).filter_by(event_key=key).delete()
        s.add(IEEEClockRow(scenario_id=sid, split="val", start_offset=0, scored_count=1,
                           epoch=now, as_of=now, score_ids=[score.id]))
        s.add(IEEEOutcomeRow(score_id=score.id, is_fraud=False, source="analyst_review",
                             label_time=now + timedelta(hours=1), available_at=now))
        job = s.get(ConsoleJob, sid)
        for i in range(105):
            emit(s, job, "duplicate", tid, attempt=str(i))
            add_audit_event(s, RETRY, "test", key, {"stages": [
                {"stage_id": "original_returned", "service": "api", "details": {"index": i}}]})
    pair(c, viewer=True)
    early = c.get(path).json()
    assert "is_fraud" not in str(early)
    assert early["truncated"] and len(early["checkpoints"]) == 100
    assert early["retry_count"] == 105
    trace = early["trace"]
    assert trace["origin"] == "legacy" and trace["stages"][-1]["status"] == "unknown"
    assert [a[0]["details"]["index"] for a in trace["retries"]] == list(range(80, 105))
    with c.app.state.sessions.begin() as s:
        s.get(IEEEClockRow, sid).as_of = now + timedelta(hours=1)
    late = c.get(path).json()["trace"]
    assert late["stages"][-1]["details"]["is_fraud"] is False
    assert late["prediction"] == r.json()
