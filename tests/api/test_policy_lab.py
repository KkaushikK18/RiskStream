from copy import deepcopy

import pytest

from riskstream.api.errors import AppError
from riskstream.console.journal import emit, progress
from riskstream.console.policy_lab import compare
from riskstream.storage.models import ConsoleJob, IEEEReplayRow
from tests.api.test_console import JOBS, SPEC, console, pair  # noqa: F401

BASE = dict(review_threshold=.2, decline_threshold=.5, model_version="m1", feature_version="f1",
            policy_version="v1", role="champion")
ROWS = [(str(i), 100, .03, BASE | dict(fraud_probability=p, decision=a))
        for i, (p, a) in enumerate([(0, "APPROVE"), (.2, "REVIEW"), (.5, "DECLINE"), (1, "DECLINE")])]


def test_comparison_and_cost():
    saved = deepcopy(ROWS)
    restore = compare(ROWS, "1")
    assert restore["cost_delta"] == restore["changes"] == 0
    assert restore["payment"]["costs"] == pytest.approx(dict(APPROVE=25, REVIEW=8.25, DECLINE=42.4))
    proposal = compare(ROWS, "1", review=.4, decline=.9, review_cost=10, capacity=.25)
    assert proposal["payment"]["original"] == "REVIEW" and proposal["payment"]["proposed"] == "APPROVE"
    assert proposal["changes"] == 2 and proposal["proposed"]["overflow"] == 0
    assert proposal["transitions"]["DECLINE"]["REVIEW"] == 1
    assert proposal["proposed"]["expected_cost"] == pytest.approx(25 + 10 + .05 * 62.5)
    assert proposal["original"]["expected_cost"] == pytest.approx(10 + .05 * 25 + .5 * 53)
    assert ROWS == saved


def test_bounds():
    assert compare(ROWS, "0", review=0, decline=1)["proposed"]["counts"]["REVIEW"] == 3
    equal = compare(ROWS, "1", review=.2, decline=.2)
    assert equal["payment"]["proposed"] == "DECLINE"
    assert equal["proposed"]["counts"]["REVIEW"] == 0
    assert compare(ROWS, "1", capacity=0)["proposed"]["overflow"] == 1
    with pytest.raises(AppError) as exc:
        compare(ROWS, "1", review=.7)
    assert exc.value.code == "invalid_thresholds"


@pytest.mark.parametrize("patch,code", [
    ({"review_threshold": None, "decline_threshold": None}, "unsupported_policy"),
    ({"policy_version": "different"}, "mixed_policy"),
    ({"model_version": "different"}, "mixed_policy"),
    ({"decision": "DECLINE"}, "inconsistent_score"),
])
def test_incompatible(patch, code):
    rows = deepcopy(ROWS)
    rows[0][3].update(patch)
    with pytest.raises(AppError) as err:
        compare(rows, "1")
    assert err.value.code == code


def test_freeze_and_scope(console):  # noqa: F811
    c = console
    sid = c.post(JOBS, json=SPEC, headers=pair(c)).json()["scenario_id"]
    path = f"{JOBS}/{sid}/transactions/0/policy-lab"

    def commit(i):
        tid, amount, cap, result = ROWS[i]
        with c.app.state.sessions.begin() as s:
            job = s.get(ConsoleJob, sid)
            s.add(IEEEReplayRow(scenario_id=sid, transaction_id=tid, review_limit=cap, amount=amount,
                                event_time_s=100, request_sha256="a" * 64, submitted_by="test",
                                fields={}, features={}, result=result))
            progress(job, "committed")
            emit(s, job, "decision_committed", tid)

    assert c.get(path).status_code == 409
    commit(0)
    pair(c, viewer=True)
    page = c.get(path)
    assert page.headers["cache-control"] == "no-store"
    snapshot = page.json()
    assert snapshot["partial"] and snapshot["size"] == 1
    commit(1)
    assert c.get(path, params={"cursor": snapshot["cursor"]}).json() == snapshot
    assert c.get(path).json()["size"] == 2
    for bad in ["review=0.6&decline=0.1", "review=-1", "capacity=1.01", "review_cost=-1", "decline=nan"]:
        assert c.get(path + "?" + bad).status_code == 422
    assert c.get(path + "?cursor=500").status_code == 409
    assert c.get(path).json()["changes"] == 0
    pair(c, "other")
    assert c.get(path).status_code == 404
    c.cookies.clear()
    assert c.get(path).status_code == 401
