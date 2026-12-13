from riskstream.console.access import issue
from riskstream.storage.models import ConsoleItem, IEEEReplayRow
from tests.api.test_console import JOBS, ORIGIN, ROOT, SPEC, console, pair  # noqa: F401


def analyst(c, name):
    with c.app.state.sessions.begin() as s:
        code = issue(s, "demo", False, name)
    resp = c.post(ROOT + "/session", json={"code": code}, headers=ORIGIN).json()
    assert resp["analyst"] == name
    return ORIGIN | {"X-CSRF-Token": resp["csrf"]}


def test_investigation(console):  # noqa: F811
    c = console
    headers = pair(c)
    sid = c.post(JOBS, headers=headers, json=SPEC).json()["scenario_id"]
    path = f"{JOBS}/{sid}/cases"
    assert c.get(path).json()["items"] == []
    with c.app.state.sessions.begin() as s:
        for i in range(28):
            ids = dict(scenario_id=sid, transaction_id=str(i))
            if i != 27:
                s.add(ConsoleItem(**ids, digest="a"*64))
            s.add(IEEEReplayRow(**ids, amount=10, event_time_s=42, request_sha256="a"*64,
                                submitted_by="test", fields={}, features={},
                                result=dict(decision="REVIEW" if i else "APPROVE", fraud_probability=i/100)))
    page = c.get(path).json()
    assert page["more"] and len(page["items"]) == 25
    assert page["items"][0]["transaction_id"] == "26"
    assert len(c.get(path + "?offset=25").json()["items"]) == 1
    for tid in ("0", "27", "28"):
        assert c.get(path + "/" + tid).status_code == 404
    url = path + "/26"

    def act(rev, action, **extra):
        return c.post(url, headers=headers, json=dict(revision=rev, action=action, note="Evidence") | extra)

    assert act(0, "claim").status_code == 403
    headers = pair(c, viewer=True)
    assert act(0, "claim").status_code == 403
    headers = analyst(c, "alice")
    assert act(0, "resolve", resolution="fraud").status_code == 409
    assert act(0, "claim", note="   ").status_code == 422
    assert act(0, "claim", actor="bob").status_code == 422
    assert act(0, "claim").json()["assignee"] == "alice"
    assert act(0, "claim").status_code == 409
    assert act(1, "note").json()["revision"] == 2
    assert act(2, "resolve").status_code == 422
    headers = analyst(c, "bob")
    assert act(2, "release").status_code == 403
    assert act(2, "resolve", resolution="fraud").status_code == 403
    headers = analyst(c, "alice")
    assert act(2, "release").json()["status"] == "open"
    headers = analyst(c, "bob")
    assert act(3, "claim").status_code == 200
    assert act(4, "resolve", resolution="fraud").json()["resolution"] == "fraud"
    assert len(c.get(path + "?status=resolved").json()["items"]) == 1
    assert act(5, "note").status_code == 409
    headers = analyst(c, "alice")
    assert act(5, "reopen").json()["assignee"] == "alice"
    assert c.get(path + "?status=resolved").json()["items"] == []
    assert len(c.get(path + "?status=assigned").json()["items"]) == 1
    assert not c.get(path + "?status=open").json()["more"]
    headers = pair(c, viewer=True)
    case = c.get(url).json()
    assert case["resolution"] is None and case["history"][4]["resolution"] == "fraud"
    assert [e["actor"] for e in case["history"]] == ["alice"]*3 + ["bob"]*2 + ["alice"]
    pair(c, owner="other")
    assert c.get(path).status_code == c.get(url).status_code == 404
