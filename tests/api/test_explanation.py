from types import SimpleNamespace

import numpy as np
import pytest

from riskstream.console.runner import Runner
from riskstream.inference.explanation import (
    Explainer,
    ExplanationUnavailable,
    policy_reason,
    vector_digest,
    verify_contributions,
)
from tests.api.test_console import JOBS, SPEC, console, pair  # noqa: F401
from tests.streaming.fakes import FakeProducer

RESULT = dict(fraud_probability=0.25, review_threshold=0.2, decline_threshold=0.5, decision="REVIEW",
              role="champion", policy_version="saved", model_version="m1", feature_version="f1")


@pytest.mark.parametrize("probability,decision", [(0, "APPROVE"), (0.2, "REVIEW"), (0.5, "DECLINE"), (1, "DECLINE")])
def test_threshold_boundaries(probability, decision):
    result = RESULT | dict(fraud_probability=probability, decision=decision)
    assert policy_reason(result, 10, {})["decision"] == decision
    with pytest.raises(ExplanationUnavailable):
        policy_reason(result | dict(decision="wrong"), 10, {})


def test_costs_are_historical():
    result = RESULT | dict(review_threshold=None, decline_threshold=None)
    costs = dict(fraud_loss_fixed=0, fraud_loss_amount_fraction=1, review_cost=1,
                 review_fraud_catch_rate=1, false_decline_cost=10)
    assert policy_reason(result, 100, {})["strategy"] == "unavailable"
    reason = policy_reason(result, 100, {"costs": costs})
    assert reason["expected_costs"] == {"REVIEW": 1, "APPROVE": 25, "DECLINE": 7.5}


def test_attribution_guards(monkeypatch):
    for values in ([1], [1, 2], [float("nan"), 1]):
        with pytest.raises(ExplanationUnavailable):
            verify_contributions(values, 1, 1)
    names = ["a", "b"]
    features = {"b": None, "a": 2.0}
    bundle = SimpleNamespace(metadata={"estimator": "lightgbm"}, calibrator=SimpleNamespace(method="sigmoid"))
    model = SimpleNamespace(bundle=bundle, bundle_digest="sha", feature_names=names, model_version="m1",
                            feature_version="f1")
    registry = SimpleNamespace(specs=[SimpleNamespace(name=n, description=n, group="test") for n in names])
    evidence = dict(bundle="sha", vector=vector_digest(features, names))
    service = Explainer()

    def predict(m, x):
        assert x.dtype == np.float32 and x[0, 0] == 2 and np.isnan(x[0, 1])
        return 1, 0.731, 0.25, np.array([-1, 2, 0])

    monkeypatch.setattr(service, "_predict", predict)
    report = service.explain(model, registry, RESULT, features, 10, evidence)
    assert report["contributions"][0]["name"] == "b" and report["contributions"][0]["missing"]
    assert report["fingerprints_verified"]
    assert not service.explain(model, registry, RESULT, features, 10, {})["fingerprints_verified"]
    for patch in [dict(model_version="m2"), dict(feature_version="other"), dict(fraud_probability=0.3)]:
        with pytest.raises(ExplanationUnavailable):
            service.explain(model, registry, RESULT | patch, features, 10, evidence)
    for invalid in [dict(a=2), features | dict(a=3)]:
        with pytest.raises(ExplanationUnavailable):
            service.explain(model, registry, RESULT, invalid, 10, evidence)
    with pytest.raises(ExplanationUnavailable):
        service.explain(model, registry, RESULT, features, 10, evidence | dict(bundle="different"))


def test_explanation_scope(console):  # noqa: F811
    c = console
    h = pair(c)
    sid = c.post(JOBS, json=SPEC, headers=h).json()["scenario_id"]
    path = f"{JOBS}/{sid}/transactions/p0/explanation"
    assert c.get(path).status_code == 404
    assert Runner(c.app.state.sessions, FakeProducer()).tick()
    pair(c, viewer=True)
    assert c.get(path).json()["error"]["code"] == "pending"
    pair(c, "other")
    assert c.get(path).status_code == 404
    c.cookies.clear()
    assert c.get(path).status_code == 401
