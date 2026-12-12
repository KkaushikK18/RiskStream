import json
import threading
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from riskstream.inference.release import active, guard, selected, transition
from riskstream.inference.release_cli import status
from riskstream.storage.models import AuditEventRow, ModelDeploymentRow, OutboxEventRow, PredictionRow
from tests.api.conftest import auth
from tests.conftest import txn


@pytest.fixture
def release(make_client, artifacts, tmp_path):
    policy = json.loads(artifacts["policy"].read_text())
    policy.update(policy_version="approved-2", approval={"status": "approved", "approved_by": "fixture"},
                  thresholds={"review": 1, "decline": 1})
    path = tmp_path / "approved.json"
    path.write_text(json.dumps(policy))
    client = make_client(rollout_candidates={"paysim": {"policy": str(path)}})
    controller = client.app.state.rollouts["paysim"]
    sessions = client.app.state.sessions
    with sessions.begin() as s:
        transition(s, "paysim", "operator", controller.candidate)
    return client, controller, sessions


def pay(client, key):
    response = client.post("/v1/score", headers=auth(), json=txn(key))
    assert response.status_code in (200, 201), response.text
    return response.json()


def test_traffic_steps_and_manual_rollback(release):
    client, controller, sessions = release
    with sessions.begin() as s, pytest.raises(ValueError, match="100 healthy"):
        transition(s, "paysim", "operator", controller.candidate, 1)
    for i in range(100):
        assert pay(client, f"shadow{i}")["policy_version"] == "test-1"
    controller.pool.submit(lambda: None).result(timeout=10)
    with sessions.begin() as s:
        assert s.query(PredictionRow).filter_by(role="shadow").count() == 100
        assert s.query(OutboxEventRow).count() == 100
        summary = status(s, "paysim")
        assert summary["attempts"] == 100 and summary["served"] == 0
        assert summary["candidate"]["mature_label_metrics"] is None
        assert status(s, "ieee_cis")["mode"] == "baseline"
        with pytest.raises(ValueError, match="one stage"):
            transition(s, "paysim", "operator", controller.candidate, 25)
    for percent in (1, 5, 25, 100):
        with sessions.begin() as s:
            transition(s, "paysim", "operator", controller.candidate, percent)
        if percent < 100:
            other = next(k for i in range(100) if not selected(k := f"other{percent}-{i}", percent))
            assert pay(client, other)["policy_version"] == "test-1"
        chosen = (k for i in range(50000) if selected(k := f"step{percent}-{i}", percent))
        for _ in range(100 if percent < 100 else 1):
            key = next(chosen)
            first = pay(client, key)
            assert first["policy_version"] == "approved-2"
    with sessions.begin() as s:
        transition(s, "paysim", "operator")
    assert pay(client, "restored")["policy_version"] == "test-1"
    retry = pay(client, key)
    assert retry["idempotent_replay"] and retry["policy_version"] == first["policy_version"]
    assert retry["role"] == first["role"] == "canary"
    with sessions() as s:
        assert s.query(ModelDeploymentRow).filter_by(rollout_dataset="paysim").count() == 6
        assert s.query(AuditEventRow).filter_by(event_type="rollout.changed").count() == 6
        assert active(s, "paysim").rollout["mode"] == "baseline"
        assert s.query(PredictionRow).filter_by(transaction_id=key, role="canary").count() == 1


def test_shadow_failure_isolated(release, monkeypatch):
    client, controller, sessions = release
    wait = threading.Event()

    def fail(*args):
        wait.wait(5)
        raise RuntimeError("failed candidate")

    monkeypatch.setattr(controller.candidate, "score", fail)
    try:
        assert pay(client, "async")["policy_version"] == "test-1"
    finally:
        wait.set()
    controller.pool.submit(lambda: None).result(timeout=10)
    with sessions() as s:
        assert status(s, "paysim")["errors"] == 1
        assert s.query(PredictionRow).count() == 1


@pytest.mark.parametrize("reason", ["latency", "candidate_error", "artifact_mismatch"])
def test_automatic_rollback(release, monkeypatch, reason):
    import time

    client, controller, sessions = release
    with sessions.begin() as s:
        # Seed a canary to isolate the automatic circuit breaker from the progression test.
        row = active(s, "paysim")
        row.rollout = row.rollout | {"mode": "canary", "percent": 100}

    def broken(*args):
        if reason == "latency":
            time.sleep(0.3)
        raise ArithmeticError()

    if reason == "artifact_mismatch":
        controller.candidate.identity["candidate"] = "changed"
    monkeypatch.setattr(controller.candidate, "score", broken)
    assert pay(client, "failed")["policy_version"] == "test-1"
    with sessions() as s:
        assert status(s, "paysim")["reason"] == reason
        assert s.scalar(select(OutboxEventRow)).payload["policy_version"] == "test-1"
    assert pay(client, "next")["policy_version"] == "test-1"


def test_distribution_guards():
    pair = dict(ms=1, base_p=0.1, p=0.1, decision="APPROVE")
    assert guard([pair] * 100, 0.02) is None
    assert guard([pair | {"p": 0.7}] * 100, 0.02) == "score_shift"
    assert guard([pair | {"decision": "REVIEW"}] * 100, 0.02) == "review_capacity"
    assert guard([pair | {"ms": 101}], 0.02) == "latency"
    assert guard([pair | {"error": "error"}], 0.02) == "candidate_error"


def test_amount_aware_policy(release, monkeypatch):
    _, controller, _ = release
    c = controller.candidate
    c.identity["strategy"] = "amount_aware"
    monkeypatch.setattr(c.model, "predict_one", lambda _: 0.1)
    assert c.score({}, 1)[1].decision == "APPROVE"
    assert c.score({}, 1000)[1].decision == "REVIEW"
    monkeypatch.setattr(c.model, "predict_one", lambda _: 0.99)
    assert c.score({}, 1000)[1].decision == "DECLINE"


def test_unapproved_and_missing_evaluation(release):
    from riskstream.inference.release import eligible

    _, controller, sessions = release
    c = controller.candidate
    with sessions() as s:
        c.approval = {}
        with pytest.raises(ValueError, match="named"):
            eligible(s, c)
        c.approval = {"approved_by": "fixture", "evaluation_id": 1}
        c.model = SimpleNamespace(policy=c.model.policy, model_version="other")
        with pytest.raises(ValueError, match="evaluation"):
            eligible(s, c)


def test_model_release_requires_matching_promotion_and_latest_evaluation(release):
    from riskstream.inference.release import eligible
    from riskstream.storage.models import ModelEvaluationRow
    from riskstream.storage.repositories.events import add_audit_event

    _, controller, sessions = release
    c = controller.candidate
    c.model = SimpleNamespace(policy=c.model.policy, model_version="new-model")

    def proof(model):
        return dict(model_version=model.model_version, policy_version=model.policy.policy_version,
                    thresholds=dict(review=model.policy.review_threshold, decline=model.policy.decline_threshold))

    with sessions.begin() as s:
        record = dict(champion_version=c.baseline.model_version, challenger_version="new-model",
                      dataset_ref="test-window")
        ev = ModelEvaluationRow(**record, passed=True, result=dict(dataset="paysim", decision="promotable",
                                failed_gates=[], champion=proof(c.baseline), challenger=proof(c.model)))
        s.add(ev)
        s.flush()
        c.approval["evaluation_id"] = ev.id
        with pytest.raises(ValueError, match="promotion"):
            eligible(s, c)
        add_audit_event(s, "model_promoted", "operator", "new-model", {"evaluation_id": ev.id})
        s.flush()
        eligible(s, c)
        s.add(ModelEvaluationRow(**record, passed=False, result={}))
        s.flush()
        with pytest.raises(ValueError, match="evaluation"):
            eligible(s, c)


@pytest.mark.parametrize("reason", ["score_shift", "review_capacity"])
def test_population_rollback(release, reason):
    from riskstream.storage.repositories.events import add_audit_event

    client, controller, sessions = release
    with sessions.begin() as s:
        row = active(s, "paysim")
        row.rollout = row.rollout | {"mode": "canary", "percent": 100}
        for i in range(99):
            data = dict(ms=1, base_p=0.1, p=0.8 if reason == "score_shift" else 0.1,
                        decision="REVIEW" if reason == "review_capacity" else "APPROVE")
            add_audit_event(s, f"rollout.sample.{row.id}", "test", str(i), data)
    assert pay(client, "breach")["policy_version"] == "test-1"
    with sessions() as s:
        assert status(s, "paysim")["reason"] == reason


def test_cli_rehearsal(release, db_url, monkeypatch, capsys):
    from riskstream.cli import build_parser
    from riskstream.inference import release_cli

    client, controller, sessions = release
    settings = client.app.state.settings.model_copy(update={"migration_database_url": db_url})
    monkeypatch.setattr(release_cli, "get_settings", lambda: settings)
    parser = build_parser()

    def command(*args):
        parsed = parser.parse_args([*args, "--dataset", "paysim"])
        assert parsed.func(parsed) == 0
        return json.loads(capsys.readouterr().out)

    assert command("rollback", "--actor", "fixture")["mode"] == "baseline"
    assert command("deploy", "--mode", "shadow", "--actor", "fixture")["mode"] == "shadow"
    assert pay(client, "cli")["role"] == "champion"
    controller.pool.submit(lambda: None).result(timeout=10)
    summary = command("rollout-status")
    assert summary["attempts"] == 1
    assert client.get("/v1/rollouts/paysim", headers=auth("reader")).json() == summary | {"candidate_loaded": True}
    assert client.get("/v1/rollouts/paysim", headers=auth("scorer")).status_code == 403
    assert client.get("/v1/rollouts/ieee_cis?generation=1", headers=auth()).status_code == 404
    with pytest.raises(ValueError, match="100 healthy"):
        command("deploy", "--mode", "canary", "--percent", "1", "--actor", "fixture")
    assert command("rollback", "--actor", "fixture")["reason"] == "manual"
