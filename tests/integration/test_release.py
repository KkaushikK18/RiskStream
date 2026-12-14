"""Opt-in release verification on the local IEEE artifacts and disposable PostgreSQL."""

import json
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from riskstream.api.main import create_app
from riskstream.api.security import hash_key
from riskstream.config import PROJECT_ROOT, Settings
from riskstream.features.ieee_cis import features_dir
from riskstream.inference.release import active, selected, transition
from riskstream.inference.release_cli import status
from riskstream.storage.repositories.ieee_replay import event_key
from riskstream.streaming.ieee_replay import payments
from scripts.audit_ieee_serving import POLICY, VERSION
from tests.integration.test_postgres import URL
from tests.integration.test_postgres import pg_engine as engine  # noqa: F401

pytestmark = pytest.mark.skipif(not URL or os.getenv("RISKSTREAM_TEST_IEEE") != "1",
                                reason="Requires local artifacts and a disposable database")


def test_ieee_release(engine, tmp_path, monkeypatch):  # noqa: F811
    from mlflow import MlflowClient

    from riskstream.training import compare

    copy = tmp_path / "registry.db"
    original = sqlite3.connect(f"file:{(PROJECT_ROOT / 'mlflow.db').as_posix()}?mode=ro", uri=True)
    dest = sqlite3.connect(copy)
    try:
        original.backup(dest)
    finally:
        original.close()
        dest.close()
    registry = MlflowClient(tracking_uri=f"sqlite:///{copy.as_posix()}")
    monkeypatch.setattr(compare, "_client", lambda: registry)
    key = "isolated-release-key"
    headers = {"X-API-Key": key}
    settings = Settings(_env_file=None, database_url=URL, ieee_features_path=str(features_dir()),
                        ieee_model_bundle_path=f"models/candidates/{VERSION}", ieee_policy_path=str(POLICY),
                        rollout_candidates={"ieee_cis": {"registry": "riskstream-ieee_cis", "alias": "challenger"}},
                        api_keys=[dict(name="probe", roles=["scorer", "reader", "labeler"], sha256=hash_key(key))])
    endpoint = "/v1/ieee-cis/score"
    with TestClient(create_app(settings, engine=engine)) as client:
        controller = client.app.state.rollouts["ieee_cis"]
        assert controller.candidate.model.model_version != VERSION
        with Session(engine) as s, s.begin():
            transition(s, "ieee_cis", "test", controller.candidate)
        for item in payments("alias", "val", 0, 100):
            r = client.post(endpoint, headers=headers, json=item.model_dump()).raise_for_status()
            assert r.json()["model_version"] == VERSION
        controller.pool.submit(lambda: None).result(timeout=30)
        with Session(engine) as s:
            assert status(s, "ieee_cis")["attempts"] == 100
            assert status(s, "ieee_cis")["errors"] == 0
            with pytest.raises(ValueError, match="approval|evaluation"):
                transition(s, "ieee_cis", "test", controller.candidate, 1)
        with Session(engine) as s, s.begin():
            transition(s, "ieee_cis", "test")

    policy = json.loads(POLICY.read_bytes())
    policy.update(policy_version="fixture-amount", strategy="amount_aware",
                  approval={"status": "approved", "approved_by": "test"})
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(policy))
    settings.rollout_candidates = {"ieee_cis": {"policy": str(path)}}
    with TestClient(create_app(settings, engine=engine)) as client:
        controller = client.app.state.rollouts["ieee_cis"]
        with Session(engine) as s, s.begin():
            transition(s, "ieee_cis", "test", controller.candidate)
        for item in payments("amount", "val", 0, 100):
            client.post(endpoint, headers=headers, json=item.model_dump()).raise_for_status()
        controller.pool.submit(lambda: None).result(timeout=30)
        clock = "/v1/ieee-cis/scenarios/amount/clock"
        client.post(clock, headers=headers, json=dict(split="val", count=100, elapsed_s=90*86400)).raise_for_status()
        with Session(engine) as s, s.begin():
            stats = status(s, "ieee_cis")
            assert stats["attempts"] == 100 and stats["errors"] == 0
            assert stats["candidate"]["mature_label_metrics"]["n"] > 0
            amount_shadow = stats
            print("Amount-aware policy", stats["guard"], stats["candidate"])
            if stats["guard"]:
                with pytest.raises(ValueError, match="healthy"):
                    transition(s, "ieee_cis", "test", controller.candidate, 1)
                transition(s, "ieee_cis", "test")
            else:
                transition(s, "ieee_cis", "test", controller.candidate, 1)
                transition(s, "ieee_cis", "test")

    # A separate approved test-only policy exercises canary even if the amount-aware queue is full.
    policy.update(strategy="threshold", policy_version="fixture-routing", thresholds={"review": 1, "decline": 1})
    path.write_text(json.dumps(policy))
    with TestClient(create_app(settings, engine=engine)) as client:
        controller = client.app.state.rollouts["ieee_cis"]
        with Session(engine) as s, s.begin():
            transition(s, "ieee_cis", "test", controller.candidate)
        for item in payments("routing", "val", 0, 100):
            client.post(endpoint, headers=headers, json=item.model_dump()).raise_for_status()
        controller.pool.submit(lambda: None).result(timeout=30)
        with Session(engine) as s, s.begin():
            routing_shadow = status(s, "ieee_cis")
            transition(s, "ieee_cis", "test", controller.candidate, 1)
        payment = next(p for p in payments("canary", "val", 0, 1024)
                       if selected(event_key("canary", p.transaction_id), 1))
        body = payment.model_dump()
        first = client.post(endpoint, headers=headers, json=body).raise_for_status().json()
        assert first["role"] == "canary" and first["policy_version"] == "fixture-routing"
        with Session(engine) as s, s.begin():
            routing_canary = status(s, "ieee_cis")
            transition(s, "ieee_cis", "test")
            restored = status(s, "ieee_cis")
            assert active(s, "ieee_cis").rollout["mode"] == "baseline"
        assert client.post(endpoint, headers=headers, json=body).json()["role"] == "canary"
        assert routing_canary["served"] == 1 and restored["mode"] == "baseline"
        directory = os.getenv("RISKSTREAM_VALIDATION_DIR")
        if directory:
            evidence = dict(amount=amount_shadow, shadow=routing_shadow, canary=routing_canary,
                            rollback=restored, retry_role=first["role"])
            (Path(directory) / "rehearsal.json").write_text(json.dumps(evidence, indent=2), encoding="utf8")
