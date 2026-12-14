from riskstream.inference.release import transition
from riskstream.storage.models import ModelEvaluationRow
from tests.api.test_console import ROOT, pair
from tests.api.test_release import pay, release  # noqa: F401

PATH = ROOT + "/releases/"


def test_governance_read_only(client):
    c = client
    c.base_url = "https://testserver"
    assert c.get(PATH + "ieee_cis").status_code == 401
    headers = pair(c, viewer=True)
    assert c.get(PATH + "invalid").status_code == 422
    assert c.get(PATH + "ieee_cis?generation=0").status_code == 422
    assert c.get(PATH + "ieee_cis?generation=1").status_code == 404
    assert c.post(PATH + "ieee_cis", headers=headers, json={"percent": 100}).status_code == 405
    with c.app.state.sessions.begin() as s:
        s.add(ModelEvaluationRow(champion_version="first", challenger_version="second",
                                 dataset_ref="private-path", passed=False, result={
                                     "dataset": "ieee_cis", "champion_bundle": "private-path",
                                     "gates": [dict(name="cost", passed=False, value=-1, threshold=0)],
                                     "champion": {"model_version": "first", "days": ["private-path"]},
                                     "challenger": {"model_version": "second"}}))
    response = c.get(PATH + "ieee_cis")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    doc = response.json()
    assert doc["mode"] == "baseline" and doc["loaded"] is None and not doc["history"]
    assert not doc["evaluation"]["passed"] and not doc["evaluation"]["matches_baseline"]
    assert "private-path" not in response.text
    demo = doc["rehearsal"]
    assert demo["amount"]["guard"] == "review_capacity"
    assert demo["amount"]["candidate"]["review_share"] == .1
    assert demo["shadow"]["attempts"] == 100 and not demo["shadow"]["guard"]
    assert demo["canary"]["percent"] == demo["canary"]["served"] == 1
    assert demo["rollback"]["mode"] == "baseline" and demo["retry_role"] == "canary"
    assert c.get(PATH + "paysim").json()["evaluation"] is None
    assert c.get(PATH + "paysim").json()["rehearsal"] is None


def test_governance_shadow_history(release):  # noqa: F811
    c, controller, sessions = release
    pay(c, "private-payment")
    controller.pool.submit(lambda: None).result(timeout=10)
    c.base_url = "https://testserver"
    pair(c)
    path = PATH + "paysim"
    response = c.get(path)
    state = response.json()
    assert state["mode"] == "shadow" and state["loaded"]["matches_active"]
    assert state["evidence"]["attempts"] == 1 and state["evidence"]["served"] == 0
    assert "private-payment" not in response.text and "bundle_path" not in response.text
    generation = state["current_id"]
    assert c.get(PATH + f"ieee_cis?generation={generation}").status_code == 404
    with sessions.begin() as s:
        transition(s, "paysim", "test", reason="review_capacity")
    current = c.get(path).json()
    assert current["mode"] == "baseline" and current["evidence"]["reason"] == "review_capacity"
    assert len(current["history"]) == 2 and current["current_id"] != generation
    old = c.get(path, params={"generation": generation}).json()
    assert old["evidence"]["status"] == "inactive" and old["evidence"]["mode"] == "shadow"
    assert old["current_id"] == current["current_id"]
