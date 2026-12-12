"""Load independent serving artifacts for PaySim and IEEE-CIS replay."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from riskstream.config import Settings, resolve_path
from riskstream.features.ieee_cis import IEEERegistry
from riskstream.features.ieee_online import IEEEOnlineFeatures
from riskstream.features.registry import FeatureRegistry
from riskstream.inference.model_loader import LoadedModel, ModelLoadError, load_serving_model
from riskstream.logging_config import get_logger

logger = get_logger("riskstream.runtimes")


@dataclass(frozen=True)
class ModelRuntime:
    registry: FeatureRegistry | IEEERegistry | None = None
    model: LoadedModel | None = None
    ieee_features: IEEEOnlineFeatures | None = None
    error: str | None = None


def load_runtimes(settings: Settings, paysim: FeatureRegistry, require_approved: bool,
                  injected: LoadedModel | None = None) -> dict[str, ModelRuntime]:
    runtimes = {}
    try:
        model = injected or load_serving_model(settings.model_bundle_path, settings.policy_path,
                                               paysim, require_approved)
        runtimes["paysim"] = ModelRuntime(paysim, model)
    except Exception as exc:
        logger.error("PaySim model unavailable: %s", exc)
        runtimes["paysim"] = ModelRuntime(paysim, error=str(exc) or "Model load failed")

    bundle = settings.ieee_model_bundle_path
    policy = settings.ieee_policy_path
    features = settings.ieee_features_path
    if not any((bundle, policy, features)):
        runtimes["ieee_cis"] = ModelRuntime()
        return runtimes

    try:
        if not (bundle and policy and features):
            raise ModelLoadError("IEEE replay requires bundle, policy and feature directory")
        directory = resolve_path(features)
        registry = IEEERegistry.load(directory)
        raw = (directory / "encoders.json").read_bytes()
        if hashlib.sha256(raw).hexdigest()[:16] != registry.encoders_sha256:
            raise ModelLoadError("IEEE encoders changed during startup")
        encoders = json.loads(raw)
        model = load_serving_model(resolve_path(bundle), resolve_path(policy), registry, require_approved)
        runtimes["ieee_cis"] = ModelRuntime(registry, model, IEEEOnlineFeatures(registry, encoders))
    except Exception as exc:
        logger.error("IEEE-CIS model unavailable: %s", exc)
        runtimes["ieee_cis"] = ModelRuntime(error="IEEE-CIS artifacts unavailable")
    return runtimes
