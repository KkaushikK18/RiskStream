"""Local IEEE-CIS TreeSHAP explanations from a committed scoring snapshot."""

import hashlib
import math
import threading

import numpy as np

from riskstream.inference.release import action_costs
from riskstream.models.evaluation import CostMatrix


class ExplanationUnavailable(ValueError):
    """The original decision cannot be reproduced safely."""


def vector_digest(features, names):
    # Match the serving float32 conversion, including missing values and signed zero.
    x = np.asarray([features[name] for name in names], dtype="<f4")
    x[np.isnan(x)] = np.nan
    x[x == 0] = 0
    return hashlib.sha256(x.tobytes()).hexdigest()


def policy_reason(result, amount, evidence):
    p = result["fraud_probability"]
    review, decline = result["review_threshold"], result["decline_threshold"]
    if review is None and decline is None:
        if "costs" not in evidence:
            return dict(strategy="unavailable", decision=result["decision"])
        costs = action_costs(p, amount, CostMatrix(**evidence["costs"]))
        action = min(costs, key=costs.get)
        reason = dict(strategy="amount_aware", expected_costs=costs)
    elif review is not None and decline is not None and 0 <= review <= decline:
        action = "DECLINE" if p >= decline else "REVIEW" if p >= review else "APPROVE"
        reason = dict(strategy="threshold", review=review, decline=decline)
    else:
        raise ExplanationUnavailable("The stored policy cutoffs are incomplete.")
    if action != result["decision"]:
        raise ExplanationUnavailable("The stored policy does not reproduce the recorded action.")
    return dict(**reason, decision=action)


def verify_contributions(values, margin, count):
    if len(values) != count + 1 or not np.isfinite(values).all() or not math.isfinite(margin):
        raise ExplanationUnavailable("Invalid model contributions.")
    total = math.fsum(values)
    if not math.isclose(total, margin, abs_tol=1e-6, rel_tol=1e-7):
        raise ExplanationUnavailable("Contributions do not reconstruct the raw margin.")
    return abs(total - margin)


class Explainer:
    """One independent booster per process. Never run TreeSHAP on the serving predictor."""

    def __init__(self):
        self._lock = threading.Lock()
        self._model = None
        self._booster = None

    def _predict(self, model, x):
        import lightgbm as lgb

        with self._lock:
            if self._model is not model:
                with model._lock:
                    text = model.bundle.model.booster_.model_to_string()
                self._booster = lgb.Booster(model_str=text)
                self._model = model
            predict = self._booster.predict
            margin = float(predict(x, raw_score=True, num_threads=1)[0])
            scores = predict(x, num_threads=1)
            calibrated = float(model.bundle.calibrator.transform(scores)[0])
            values = predict(x, pred_contrib=True, num_threads=1)[0]
            return margin, float(scores[0]), calibrated, values

    def explain(self, model, registry, result, features, amount, evidence):
        if (model is None or not getattr(model, "bundle_digest", None)
                or model.model_version != result["model_version"]
                or model.feature_version != result["feature_version"]):
            raise ExplanationUnavailable("The original model and feature version must be loaded.")
        if model.bundle.metadata.get("estimator") != "lightgbm":
            raise ExplanationUnavailable("This model does not support LightGBM TreeSHAP.")
        names = model.feature_names
        if len(features) != len(names) or set(features) != set(names):
            raise ExplanationUnavailable("The stored feature vector is incomplete or incompatible.")
        if evidence and (evidence.get("bundle") != model.bundle_digest
                         or evidence.get("vector") != vector_digest(features, names)):
            raise ExplanationUnavailable("The bundle or feature vector differs from the scoring record.")
        policy = policy_reason(result, amount, evidence)
        x = np.asarray([[features[name] for name in names]], dtype=np.float32)
        margin, score, calibrated, values = self._predict(model, x)
        error = verify_contributions(values, margin, len(names))
        if not math.isclose(calibrated, result["fraud_probability"], abs_tol=1e-9, rel_tol=1e-9):
            raise ExplanationUnavailable("The calibrated probability differs from the stored prediction.")
        specs = {spec.name: spec for spec in registry.specs}
        drivers = [
            dict(name=name, description=specs[name].description, group=specs[name].group,
                 contribution=float(value), missing=features[name] is None)
            for name, value in zip(names, values[:-1], strict=True)
        ]
        drivers.sort(key=lambda d: -abs(d["contribution"]))
        return dict(model_version=model.model_version, feature_version=model.feature_version,
                    policy_version=result["policy_version"], role=result["role"], policy=policy,
                    method="LightGBM TreeSHAP", calibration=model.bundle.calibrator.method,
                    baseline=float(values[-1]), raw_margin=margin, uncalibrated_score=score,
                    probability=result["fraud_probability"], additivity_error=error,
                    fingerprints_verified=bool(evidence), contributions=drivers)
