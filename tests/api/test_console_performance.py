from datetime import timedelta

from riskstream.storage.models import ConsoleItem, ConsoleJob, IEEEClockRow, IEEEOutcomeRow, IEEEReplayRow
from tests.api.test_console import JOBS, SPEC, console, pair  # noqa: F401


def test_observed_performance(console):  # noqa: F811
    c = console
    sid = c.post(JOBS, headers=pair(c), json=SPEC).json()["scenario_id"]
    path = JOBS + "/" + sid + "/performance"
    assert c.get(path).status_code == 409
    epoch = c.app.state.cfg.simulation_epoch
    now = epoch + timedelta(days=30)
    with c.app.state.sessions.begin() as s:
        job = s.get(ConsoleJob, sid)
        job.counters = job.counters | {"committed": 2}
        ids = []
        for i, action in enumerate(["REVIEW", "APPROVE"]):
            keys = dict(scenario_id=sid, transaction_id=f"pay{i}")
            s.add(ConsoleItem(**keys, digest="a"*64))
            score = IEEEReplayRow(**keys, amount=100, event_time_s=86400, request_sha256="a"*64,
                                  submitted_by="test", fields={}, features={},
                                  result=dict(decision=action, fraud_probability=0.2, role="champion",
                                              model_version="v1", policy_version="p", feature_version="f"))
            s.add(score)
            s.flush()
            ids.append(score.id)
            s.add(IEEEOutcomeRow(score_id=score.id, label_time=now + timedelta(seconds=i),
                                 available_at=now, source="analyst_review", is_fraud=i == 1))
        s.add(IEEEClockRow(scenario_id=sid, epoch=epoch, as_of=now, score_ids=ids,
                           split="val", start_offset=0, scored_count=2))
    pair(c, viewer=True)
    resp = c.get(path)
    assert resp.status_code == 200, resp.text
    assert resp.headers["cache-control"] == "no-store"
    data = resp.json()
    assert data["labels"] == dict(released=1, unobserved=1, coverage=.5)
    assert data["overall"]["observed"]["precision"] == 0
    assert data["overall"]["observed"]["recall"] is None
    assert data["overall"]["observed"]["cost"]["false_decline_cost"] is None
    assert data["by_decision"]["APPROVE"]["unknown"] == 1
    assert data["weeks"][0]["insufficient"] and data["weeks"][0]["observed"]["precision"] is None
    assert all(key not in resp.text for key in ("oracle", "is_fraud", "label_time", "bias"))
    assert c.get(path + "?role=invalid").status_code == 422
    assert c.get(path + "?transaction_id=unknown").status_code == 404
    assert c.get(path + "?role=canary").status_code == 404
    with c.app.state.sessions.begin() as s:
        score = s.get(IEEEReplayRow, ids[1])
        score.result = score.result | {"model_version": "v2"}
    assert c.get(path).status_code == 409
    assert c.get(path + "?transaction_id=pay0").json()["overall"]["payments"] == 1
    with c.app.state.sessions.begin() as s:
        score = s.get(IEEEReplayRow, ids[1])
        score.result = score.result | {"role": "canary"}
    assert c.get(path + "?role=canary&transaction_id=pay1").json()["model_version"] == "v2"
    assert c.get(path + "?transaction_id=pay1").status_code == 404
    with c.app.state.sessions.begin() as s:
        s.get(IEEEClockRow, sid).score_ids = None
    assert c.get(path).status_code == 409
    pair(c, owner="other")
    assert c.get(path).status_code == 404
