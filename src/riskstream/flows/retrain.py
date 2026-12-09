"""The retrain flow: plan a matured window, check it, fit a challenger, tune its policy, register it, write a report.

Run it with ``python -m riskstream.cli run-flow retrain --dataset ieee_cis --as-of-day 182``. It runs in Prefect's
ephemeral mode (no server, state under ``logs/prefect_home``). The steps are the functions of
``riskstream.training.retrain``; a task adds a name, a retry policy and a record of its inputs and outcome.

Retries: the model fit is not retried (it is deterministic, so a retry would repeat ten minutes to fail again); the
policy step is retried once and the MLflow registration twice, because they talk to disk and to the tracking store.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any


def configure_prefect() -> None:
    """Point Prefect at a local state directory before it is imported, and keep it off any remote API."""
    from riskstream.config import PROJECT_ROOT

    os.environ.setdefault("PREFECT_HOME", str(PROJECT_ROOT / "logs" / "prefect_home"))
    os.environ.pop("PREFECT_API_URL", None)


configure_prefect()

from prefect import flow, get_run_logger, task  # noqa: E402

from riskstream.training import retrain as rt  # noqa: E402


@task(name="plan-window")
def plan_window_task(dataset: str, as_of_day: int | None) -> dict[str, Any]:
    from riskstream.labels.process import LabelConfig

    cfg = rt.retrain_config(dataset)
    maturity_days = int(-(-LabelConfig.load(dataset).chargeback.max_hours // 24))
    first, last = rt.data_day_range(dataset)
    as_of = int(as_of_day) if as_of_day is not None else last + 1
    plan = rt.plan_window(as_of, maturity_days=maturity_days, val_days=int(cfg["val_days"]),
                          train_days=cfg.get("train_days"), first_day=first, last_data_day=last)
    get_run_logger().info("window %s (data days %d-%d)", plan.asdict(), first, last)
    return plan.asdict()


@task(name="check-inputs")
def check_inputs_task(dataset: str, plan: dict[str, int], champion: str | None) -> dict[str, Any]:
    """Fail early and cheaply: feature version, champion bundle, and enough fraud in both windows."""
    import json

    from riskstream.features.offline import features_dir, registry_for

    manifest = json.loads((features_dir(dataset) / "feature_manifest.json").read_text())
    if manifest["feature_version"] != registry_for(dataset).version:
        raise rt.RetrainError("Feature tables were built with a different feature version; rebuild them")
    champion_dir = rt.find_champion(dataset, champion)
    if not (champion_dir / "metadata.json").exists():
        raise rt.RetrainError(f"No metadata.json in champion bundle {champion_dir}")
    p = rt.WindowPlan(**plan)
    counts = rt.check_window(p, rt.load_window(dataset, p, [], part="fit"), rt.load_window(dataset, p, [], part="val"),
                             rt.retrain_config(dataset))
    return {"champion_dir": str(champion_dir), "counts": counts}


@task(name="fit-challenger")
def fit_task(dataset: str, plan: dict[str, int], champion_dir: str, n_trials: int | None) -> dict[str, Any]:
    return rt.fit_challenger(dataset, rt.WindowPlan(**plan), Path(champion_dir), rt.retrain_config(dataset), n_trials)


@task(name="tune-policy", retries=1, retry_delay_seconds=5)
def policy_task(dataset: str, plan: dict[str, int], bundle: str) -> dict[str, Any]:
    return rt.tune_challenger_policy(dataset, Path(bundle), rt.WindowPlan(**plan))


@task(name="register-challenger", retries=2, retry_delay_seconds=3)
def register_task(dataset: str, fit: dict[str, Any], policy_path: str) -> dict[str, Any]:
    return rt.register_challenger(fit, policy_path, rt.retrain_config(dataset))


@task(name="write-report")
def report_task(result: dict[str, Any]) -> str:
    return str(rt.write_report(result))


@flow(name="retrain", log_prints=True)
def retrain_flow(dataset: str = "ieee_cis", as_of_day: int | None = None, champion: str | None = None,
                 n_trials: int | None = None) -> dict[str, Any]:
    """Leave a registered, unapproved challenger with its policy and report. Never changes the champion."""
    plan = plan_window_task(dataset, as_of_day)
    checked = check_inputs_task(dataset, plan, champion)
    fit = fit_task(dataset, plan, checked["champion_dir"], n_trials)
    policy = policy_task(dataset, plan, fit["bundle"])
    registry = register_task(dataset, fit, policy["policy"])
    result = {"dataset": dataset, "window": plan, "inputs": checked, "fit": fit, "policy": policy, "registry": registry}
    result["report"] = report_task(result)
    return result
