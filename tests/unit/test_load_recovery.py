from dataclasses import asdict
from types import SimpleNamespace

import httpx
import pytest

from loadtest.environment import load_config
from loadtest.recovery import payment, postgres_gate, score
from loadtest.recovery_stream import child
from riskstream.config import StreamingConfig
from riskstream.streaming.schemas import IngestedTransaction


def test_private_gate_rejects_demo_database():
    stack = SimpleNamespace(tag="abcdef1234", app_url="postgresql://127.0.0.1:5433/riskstream")
    with pytest.raises(RuntimeError, match="Unexpected database"), postgres_gate(stack):
        pytest.fail("unexpected connection")


def test_crash_child_rejects_shared_topics():
    with pytest.raises(RuntimeError, match="Non-test"):
        child("worker", dict(tag="abcdef1234", cfg=asdict(StreamingConfig.load())))


def test_payment_ids_and_accounts_are_distinct():
    bodies = [payment("abcdef1234", i) for i in range(13)]
    for body in bodies:
        IngestedTransaction(**body, event_id="test-event", schema_version=1)
    for key in ("transaction_id", "dest_account_id", "orig_account_id"):
        assert len({b[key] for b in bodies}) == 13


def test_failure_contract_rejects_generic_or_nonretryable_response():
    stack = SimpleNamespace(keys={"scorer": "unit"})
    for code, headers in [("overloaded", {"Retry-After": "1"}), ("dependency_unavailable", {})]:

        def respond(request, code=code, headers=headers):
            return httpx.Response(503, json={"error": {"code": code}}, headers=headers)

        with httpx.Client(base_url="http://test", transport=httpx.MockTransport(respond)) as c:
            with pytest.raises(RuntimeError, match="Wrong error contract"):
                score(c, stack, payment("abcdef1234", 0), 503)


def test_consumer_session_allows_time_for_reassignment():
    assert StreamingConfig.load().session_timeout_ms < load_config()["slo"]["worker_recovery_s"] * 1000
