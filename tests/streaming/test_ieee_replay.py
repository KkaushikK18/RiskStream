import json

import httpx
import pytest

from riskstream.api.schemas.scoring import IEEEReplayRequest
from riskstream.cli import build_parser
from riskstream.streaming.consumers import IEEEScoringProcessor, PermanentError, TransientError
from riskstream.streaming.ieee_replay import publish
from riskstream.streaming.schemas import TOPIC_IEEE_INGESTED
from tests.streaming.fakes import FakeMessage, FakeProducer


def payment(scenario="demo"):
    return IEEEReplayRequest(scenario_id=scenario, transaction_id="ieee_1", fields={"amount": 10.123})


def test_scenario_keys_and_delivery():
    prod = FakeProducer()
    assert publish([payment(), payment(), payment("other")], prod, None)["acknowledged"] == 3
    first, retry, other = prod.sent
    assert first[0] == TOPIC_IEEE_INGESTED
    assert first[1] == retry[1] != other[1]
    assert first[2] != retry[2]
    with pytest.raises(RuntimeError, match="0/1"):
        publish([payment()], FakeProducer(fail_all=True), None)
    with pytest.raises(ValueError):
        publish([], prod, None)
    with pytest.raises(ValueError):
        publish([payment()], prod, 0)


def test_ieee_routing_and_failures():
    prod = FakeProducer()
    publish([payment()], prod, None)
    raw = prod.sent[0][2]
    event = json.loads(raw)
    statuses = iter([201, 200, 409, 503])

    def handle(request):
        assert request.url.path == "/v1/ieee-cis/score"
        assert request.headers["X-Correlation-ID"] == event["event_id"]
        assert json.loads(request.content) == payment().model_dump()
        return httpx.Response(next(statuses))

    with httpx.Client(base_url="http://api", transport=httpx.MockTransport(handle)) as client:
        worker = IEEEScoringProcessor(client, "test-key")
        assert worker.handle(FakeMessage(raw)) == "applied"
        assert worker.handle(FakeMessage(raw)) == "duplicate"
        with pytest.raises(PermanentError):
            worker.handle(FakeMessage(raw))
        with pytest.raises(TransientError):
            worker.handle(FakeMessage(raw))
        with pytest.raises(PermanentError):
            worker.handle(FakeMessage(event | {"schema_version": 2}))


def test_replay_cli_defaults():
    parser = build_parser()
    assert parser.parse_args(["run-scoring-worker"]).dataset == "paysim"
    assert parser.parse_args(["run-scoring-worker", "--dataset", "ieee_cis"]).dataset == "ieee_cis"
    args = parser.parse_args(["replay-ieee", "--scenario", "abc", "--offset", "30"])
    assert (args.split, args.offset, args.limit, args.rate) == ("val", 30, 100, 10)
