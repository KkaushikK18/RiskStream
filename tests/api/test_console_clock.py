from datetime import datetime, timedelta

import polars as pl

from riskstream.console.journal import progress
from riskstream.labels import ieee
from riskstream.storage.models import ConsoleItem, ConsoleJob, IEEEReplayRow
from riskstream.storage.repositories.ieee_replay import fingerprint
from tests.api.test_console import JOBS, SPEC, console, pair  # noqa: F401
from tests.api.test_ieee_scoring import replay  # noqa: F401


def test_access_and_readiness(console):  # noqa: F811
    c = console
    headers = pair(c)
    sid = c.post(JOBS, headers=headers, json=SPEC).json()["scenario_id"]
    path = JOBS + "/" + sid + "/clock"
    target = dict(elapsed_s=0, reason="Start")
    assert c.get(path).json()["base"] is None
    assert c.post(path, headers=headers, json=target).status_code == 409
    for patch in ({"elapsed_s": -1}, {"elapsed_s": True}, {"elapsed_s": 31536001},
                  {"count": 1}, {"offset": 7}, {"is_fraud": True}, {"reason": "  "}):
        assert c.post(path, headers=headers, json=target | patch).status_code == 422
    assert c.post(path, headers={"Origin": "https://testserver"}, json=target).status_code == 403
    viewer = pair(c, viewer=True)
    assert c.get(path).status_code == 200
    assert c.post(path, headers=viewer, json=target).status_code == 403
    other = pair(c, owner="other")
    assert c.get(path).status_code == c.post(path, headers=other, json=target).status_code == 404


def test_clock_persistence(console, replay, monkeypatch):  # noqa: F811
    c = console
    runtime, payload = replay
    c.app.state.runtimes["ieee_cis"] = runtime
    headers = pair(c)
    sid = c.post(JOBS, headers=headers, json=SPEC | {"count": 1}).json()["scenario_id"]
    path = JOBS + "/" + sid + "/clock"
    fields = payload["fields"]
    canonical = dict(fields, transaction_id="ieee_1", is_fraud=False)
    monkeypatch.setattr(ieee, "load_split", lambda split: pl.DataFrame([canonical]).lazy())
    with c.app.state.sessions.begin() as s:
        progress(s.get(ConsoleJob, sid), "committed")
        s.add(IEEEReplayRow(scenario_id=sid, transaction_id="ieee_1", amount=10,
                            event_time_s=fields["event_time_s"], request_sha256=fingerprint(fields),
                            submitted_by="test", fields={}, features={}, result={"decision": "REVIEW"}))
    assert c.get(path).status_code == 409
    with c.app.state.sessions.begin() as s:
        s.add(ConsoleItem(scenario_id=sid, transaction_id="ieee_1", digest=fingerprint(fields)))
    ready = c.get(path).json()
    assert ready["base"] and ready["elapsed_s"] is None and ready["history"] == []
    for seconds in (0, 3600, 7200, 7200):
        target = dict(elapsed_s=seconds, reason="Demo")
        resp = c.post(path, json=target, headers=headers)
        assert resp.status_code == 200, resp.text
    saved = c.get(path)
    assert saved.headers["cache-control"] == "no-store"
    state = saved.json()
    assert len(state["history"]) == 3
    assert state["history"][0]["actor"] == "console.demo" and state["history"][0]["reason"] == "Demo"
    assert datetime.fromisoformat(state["as_of"]) - datetime.fromisoformat(state["base"]) == timedelta(hours=2)
    assert c.post(path, json=target | {"elapsed_s": 0}, headers=headers).status_code == 409
    pair(c, viewer=True)
    assert c.get(path).json() == state
