import json
from types import SimpleNamespace

import pytest

from riskstream.features.ieee_cis import IEEERegistry, run_build_features
from riskstream.features.ieee_online import IEEEOnlineFeatures
from riskstream.inference.decision_policy import DecisionPolicy
from riskstream.inference.runtimes import ModelRuntime
from tests.api.conftest import auth
from tests.unit.test_ieee_cis import _tiny_splits

SCORE = "/v1/ieee-cis/score"
FIELDS = "/v1/ieee-cis/input-fields"


@pytest.fixture(scope="module")
def replay(tmp_path_factory):
    root = tmp_path_factory.mktemp("http_replay")
    rows = _tiny_splits(root)
    directory = root / "features"
    run_build_features(splits_dir=root / "splits", out_dir=directory)
    registry = IEEERegistry.load(directory)
    pipeline = IEEEOnlineFeatures(registry, json.loads((directory / "encoders.json").read_bytes()))
    policy = DecisionPolicy("test", "candidate", 0.2, 0.5, "unapproved", "test")
    model = SimpleNamespace(model_version="candidate", feature_version=registry.version, policy=policy,
                            predict_one=lambda features: 0.2)
    fields = rows.select(pipeline.input_names).row(0, named=True)
    return ModelRuntime(registry, model, pipeline), dict(scenario_id="demo", transaction_id="ieee_1", fields=fields)


def test_ieee_score(client, replay):
    runtime, payload = replay
    client.app.state.runtimes["ieee_cis"] = runtime
    headers = auth("scorer")
    assert client.get(FIELDS, headers=headers).json() == list(payload["fields"])
    response = client.post(SCORE, json=payload, headers=headers)
    assert response.status_code == 201
    data = response.json()
    assert data["decision"] == "REVIEW" and data["fraud_probability"] == data["review_threshold"]
    assert data["persisted"] is True and data["model_version"] == "candidate"
    assert data["scenario_id"] == "demo" and data["transaction_id"] == "ieee_1"
    assert data["latency"]["total_ms"] >= data["latency"]["feature_ms"]
    assert client.get("/openapi.json").json()["paths"][SCORE]["post"]["security"]
    for patch in [{"is_fraud": 1}, {"amount": True}, {"amount": "12"}, {"event_time_s": 123}]:
        body = payload | {"transaction_id": "invalid", "fields": payload["fields"] | patch}
        assert client.post(SCORE, json=body, headers=headers).status_code == 422
    assert client.post(SCORE, json=payload | {"isFraud": 1}, headers=headers).status_code == 422
    assert client.post(SCORE, json=payload | {"scenario_id": "!"}, headers=headers).status_code == 422
    assert client.post(SCORE, json=payload | {"transaction_id": ".."}, headers=headers).status_code == 422
    invalid = payload | {"fields": payload["fields"] | {"ProductCD": "X\x00"}}
    assert client.post(SCORE, json=invalid, headers=headers).status_code == 422
    assert client.post(SCORE, json=payload | {"padding": "x" * 16384}, headers=headers).status_code == 413


def test_ieee_history_and_retry(client, replay):
    runtime, payload = replay
    client.app.state.runtimes["ieee_cis"] = runtime
    body = payload | {"fields": payload["fields"] | {"amount": 125.637}}
    first = client.post(SCORE, json=body, headers=auth())
    assert first.status_code == 201
    location = first.headers["Location"]
    assert client.get(location, headers=auth("scorer")).status_code == 403
    detail = client.get(location, headers=auth("reader")).json()
    assert detail["amount"] == 125.637 and detail["prediction"] == first.json()
    assert detail["features"]["M2"] is None
    assert client.get(location.replace("demo", "other"), headers=auth()).status_code == 404
    retry = client.post(SCORE, json=body, headers=auth())
    assert retry.status_code == 200 and retry.json() == first.json() | {"idempotent_replay": True}
    assert client.post(SCORE, json=payload, headers=auth()).status_code == 409
    assert client.post(SCORE, json=payload | {"scenario_id": "other"}, headers=auth()).status_code == 201
    assert client.post(SCORE, json=payload | {"transaction_id": "second"}, headers=auth()).status_code == 201
    path = "/v1/ieee-cis/transactions?scenario_id=demo&limit=1"
    page = client.get(path, headers=auth()).json()
    assert page["items"][0]["transaction_id"] == "second"
    last = client.get(path + "&cursor=" + page["next_cursor"], headers=auth()).json()
    assert last == {"items": [first.json()], "next_cursor": None}


def test_ieee_timeline(client, replay):
    from riskstream.storage.models import AuditEventRow, OutboxEventRow

    runtime, payload = replay
    client.app.state.runtimes["ieee_cis"] = runtime
    invalid = auth() | {"X-IEEE-Delivery": "{}"}
    assert client.post(SCORE, json=payload, headers=invalid).status_code == 422
    first = client.post(SCORE, json=payload, headers=auth())
    url = first.headers["Location"].replace("?", "/timeline?")
    assert client.get(url, headers=auth("scorer")).status_code == 403
    assert client.get(url.replace("demo", "other"), headers=auth()).status_code == 404
    original = client.get(url, headers=auth("reader")).json()
    assert original["origin"] == "http" and original["prediction"] == first.json()
    assert [s["stage_id"] for s in original["stages"]] == [
        "request_validated", "features_prepared", "prediction_generated", "policy_applied",
        "committed", "outbox_published"]
    assert original["stages"][-1]["status"] == "pending"
    assert all(s["duration_ms"] >= 0 for s in original["stages"][1:4])
    assert client.post(SCORE, json=payload, headers=auth()).status_code == 200
    retried = client.get(url, headers=auth()).json()
    assert retried["stages"] == original["stages"]
    assert [s["stage_id"] for s in retried["retries"][0]] == ["request_validated", "original_returned"]
    with client.app.state.sessions.begin() as session:
        session.query(AuditEventRow).filter_by(subject=original["trace_id"]).delete()
        event = session.query(OutboxEventRow).filter_by(event_key=original["trace_id"]).one()
        event.attempts, event.last_error = 1, "private error"
    legacy = client.get(url, headers=auth()).json()
    assert legacy["origin"] == "legacy" and len(legacy["stages"]) == 2
    assert legacy["stages"][-1]["status"] == "retry_pending"
    assert "private error" not in str(legacy)


def test_ieee_outbox_failure_rolls_back(client, replay, monkeypatch):
    from sqlalchemy.exc import OperationalError

    from riskstream.storage.repositories import ieee_replay

    def unavailable(*args):
        raise OperationalError("outbox", {}, RuntimeError())

    runtime, payload = replay
    client.app.state.runtimes["ieee_cis"] = runtime
    with monkeypatch.context() as patch:
        patch.setattr(ieee_replay, "add_outbox_event", unavailable)
        assert client.post(SCORE, json=payload, headers=auth()).status_code == 503
    assert client.post(SCORE, json=payload, headers=auth()).status_code == 201


def test_ieee_requires_scorer_and_loaded_runtime(make_client, replay):
    client = make_client(ieee_features_path=None, ieee_policy_path=None, ieee_model_bundle_path=None)
    _, payload = replay
    for headers, status in [({}, 401), (auth("reader"), 403), (auth("scorer"), 503)]:
        assert client.post(SCORE, json=payload, headers=headers).status_code == status
        assert client.get(FIELDS, headers=headers).status_code == status


def test_scenario_clock(client, replay, monkeypatch):
    import polars as pl

    from riskstream.labels import ieee
    from riskstream.storage.models import IEEEClockRow, IEEEOutcomeRow

    runtime, payload = replay
    client.app.state.runtimes["ieee_cis"] = runtime
    canonical = dict(payload["fields"], transaction_id="ieee_1", is_fraud=False)
    monkeypatch.setattr(ieee, "load_split", lambda split: pl.DataFrame([canonical]).lazy())
    clock = "/v1/ieee-cis/scenarios/demo/clock"
    batch = {"split": "val", "count": 1}
    writer = auth("labeler")
    assert client.post(clock, json=batch, headers=auth("reader")).status_code == 403
    assert client.post(clock, json=batch, headers=writer).status_code == 409
    assert client.post(clock, json=batch | {"is_fraud": True}, headers=writer).status_code == 422
    first = client.post(SCORE, json=payload, headers=auth())
    url = first.headers["Location"].replace("?", "/timeline?")
    start = client.post(clock, json=batch, headers=writer)
    assert start.status_code == 200, start.text
    assert start.json()["observed"] == 0
    early = client.get(clock.replace("/clock", "/monitoring"), headers=auth()).json()
    assert early["labels"]["released"] == early["overall"]["matured"] == 0
    assert early["overall"]["observed"]["precision"] is None
    assert client.get(clock, headers=auth("reader")).json() == start.json()
    assert client.get(clock.replace("demo", "other"), headers=auth()).status_code == 404
    assert "is_fraud" not in client.get(url, headers=auth()).text
    with client.app.state.sessions() as session:
        assert session.query(IEEEOutcomeRow).count() == 0
    assert client.post(clock, json=batch | {"split": "test"}, headers=writer).status_code == 409
    later = batch | {"elapsed_s": 90 * 86400}
    assert client.post(clock, json=later, headers=writer).json()["observed"] == 1
    trace = client.get(url, headers=auth()).json()
    outcome = trace["stages"][-1]
    assert outcome["stage_id"] == "outcome_received"
    assert outcome["details"]["is_fraud"] is False and outcome["details"]["source"] == "analyst_review"
    assert trace["prediction"] == first.json()
    assert client.post(clock, json=later, headers=writer).status_code == 200
    assert client.post(clock, json=batch, headers=writer).status_code == 409
    assert client.get(url, headers=auth()).json() == trace
    monitor = clock.replace("/clock", "/monitoring")
    assert client.get(monitor, headers=writer).status_code == 403
    assert client.get(monitor + "?role=shadow", headers=auth()).status_code == 422
    assert client.get(monitor + "?policy_version=missing", headers=auth()).status_code == 404
    assert client.get(monitor + "?model_version=missing", headers=auth()).status_code == 404
    assert client.get(monitor.replace("demo", "other"), headers=auth()).status_code == 404
    report = client.get(monitor + "?transaction_id=ieee_1", headers=auth("reader")).json()
    assert report["overall"]["confirmed_legitimate_reviews"] == 1
    assert report["overall"]["matured"] == report["labels"]["released"] == 1
    assert report["drift"]["evaluated"] is False
    assert report["retraining"]["investigate_drift"] is None
    extra = payload | {"transaction_id": "extra"}
    assert client.post(SCORE, json=extra, headers=auth()).status_code == 201
    assert client.get(monitor + "?transaction_id=extra", headers=auth()).status_code == 404
    assert report == client.get(monitor, headers=auth()).json()
    with client.app.state.sessions.begin() as session:
        session.get(IEEEClockRow, "demo").score_ids = None
    assert client.get(monitor, headers=auth()).status_code == 409
    assert client.post(clock, json=later, headers=writer).status_code == 200
    assert report == client.get(monitor, headers=auth()).json()
    canonical["amount"] += 1
    assert client.post(clock, json=later, headers=writer).status_code == 409
