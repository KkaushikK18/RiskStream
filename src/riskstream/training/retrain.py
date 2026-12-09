"""Retraining on a matured window (Phase 7 part 4). The steps are plain functions; ``flows/retrain.py`` orchestrates them.

Rules (ADR 0017, ``configs/retrain.yaml``):

* A payment is *matured* at simulated time ``as_of_day`` when its whole day plus the longest chargeback delay has
  passed, so every label it will ever get has arrived. Only matured days are read.
* The newest ``val_days`` matured days are the challenger's validation window; the days before are the fitting window
  (all fraud plus the same deterministic negative sample as the original training).
* Features come from the existing point-in-time feature tables and the encoders of their feature version. They are not
  refitted here; refitting encoders is a new feature version.
* The original test split is never read. The challenger is judged against the champion in part 5.
* Labels are the dataset's truth for matured payments. A production retrain would see only the labels the system
  observed (declined payments never labelled); that bias is measured in ``monitor-performance``, not removed here.
* The challenger bundle goes to ``models/challengers/``, never ``models/candidates/``, so a command that picks "the
  newest candidate" can never pick a challenger by accident.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl

from riskstream.config import PROJECT_ROOT, get_settings, load_config, thresholds_config
from riskstream.features.offline import features_dir, registry_for
from riskstream.logging_config import get_logger

logger = get_logger(__name__)

IEEE_DAY0_SECONDS = 86_400
SECONDS_PER_DAY = 86_400


class RetrainError(RuntimeError):
    """The window or the data cannot support a retrain; the message says why."""


@dataclass(frozen=True)
class WindowPlan:
    as_of_day: int
    maturity_days: int
    last_matured_day: int
    val_first_day: int
    val_last_day: int
    fit_first_day: int
    fit_last_day: int

    def asdict(self) -> dict[str, int]:
        return asdict(self)


def retrain_config(dataset: str) -> dict[str, Any]:
    cfg = load_config("retrain")
    if dataset not in cfg:
        raise RetrainError(f"No retrain configuration for {dataset}; configs/retrain.yaml has {sorted(cfg)}")
    return cfg[dataset]


def plan_window(as_of_day: int, *, maturity_days: int, val_days: int, train_days: int | None = None,
                first_day: int = 0, last_data_day: int | None = None) -> WindowPlan:
    """Matured-window arithmetic. Day ``d`` is matured when ``d + 1 + maturity_days <= as_of_day``."""
    if val_days < 1 or maturity_days < 0:
        raise RetrainError("val_days must be at least 1 and maturity_days not negative")
    last_matured = int(as_of_day) - int(maturity_days) - 1
    if last_data_day is not None:
        last_matured = min(last_matured, int(last_data_day))
    val_first = last_matured - val_days + 1
    fit_last = val_first - 1
    fit_first = first_day if train_days is None else max(first_day, fit_last - int(train_days) + 1)
    if val_first < first_day or fit_last < fit_first:
        raise RetrainError(
            f"as_of_day={as_of_day} leaves no room for a fitting window: matured data ends at day {last_matured}, "
            f"the validation window would be days {val_first}-{last_matured} and data starts at day {first_day}")
    return WindowPlan(int(as_of_day), int(maturity_days), last_matured, val_first, last_matured, fit_first, fit_last)


def negative_keep(seed: int, rate: float) -> pl.Expr:
    """Same rule as the feature builder: keep all fraud and a deterministic share of legitimate payments."""
    return (pl.col("is_fraud") == 1) | (
        (pl.col("transaction_id").hash(seed=seed) % 1_000_000) < int(rate * 1_000_000))


def _day() -> pl.Expr:
    return ((pl.col("event_time_s").cast(pl.Int64) - IEEE_DAY0_SECONDS) // SECONDS_PER_DAY).alias("day")


def _scan_all(dataset: str) -> pl.LazyFrame:
    d = features_dir(dataset)
    parts = [pl.scan_parquet(d / f"{s}.parquet") for s in ("train", "val", "test") if (d / f"{s}.parquet").exists()]
    if not parts:
        raise RetrainError(f"No feature tables in {d}; run build-features")
    return pl.concat(parts, how="vertical_relaxed")


def data_day_range(dataset: str) -> tuple[int, int]:
    r = _scan_all(dataset).select(_day().min().alias("a"), _day().max().alias("b")).collect()
    return int(r["a"][0]), int(r["b"][0])


def load_window(dataset: str, plan: WindowPlan, names: list[str], *, part: str) -> pl.DataFrame:
    """``part`` is ``fit`` (sampled negatives) or ``val`` (every row). Reads only matured days."""
    first, last = (plan.fit_first_day, plan.fit_last_day) if part == "fit" else (plan.val_first_day, plan.val_last_day)
    lf = _scan_all(dataset).with_columns(_day()).filter((pl.col("day") >= first) & (pl.col("day") <= last))
    if part == "fit":
        s = load_config("ieee_cis_features")["training_sampling"] if dataset == "ieee_cis" else None
        if s is None:
            raise RetrainError(f"Negative sampling rule unknown for {dataset}")
        lf = lf.filter(negative_keep(int(s["seed"]), float(s["negative_sample_rate"])))
    cols = list(dict.fromkeys(["transaction_id", "event_time_s", "amount", "is_fraud", *names]))
    return lf.select(cols).collect()


def check_window(plan: WindowPlan, fit: pl.DataFrame, val: pl.DataFrame, cfg: dict[str, Any]) -> dict[str, int]:
    """Counts, and a failure when the window cannot support a model nobody can judge."""
    counts = {"fit_rows": len(fit), "fit_fraud": int(fit["is_fraud"].sum()), "val_rows": len(val),
              "val_fraud": int(val["is_fraud"].sum())}
    if counts["fit_fraud"] < int(cfg["min_fit_fraud"]):
        raise RetrainError(f"Only {counts['fit_fraud']} fraud cases in the fitting window (minimum {cfg['min_fit_fraud']})")
    if counts["val_fraud"] < int(cfg["min_val_fraud"]):
        raise RetrainError(f"Only {counts['val_fraud']} fraud cases in the validation window (minimum {cfg['min_val_fraud']})")
    last_used = max(int(fit.select(_day())["day"].max()), int(val.select(_day())["day"].max()))
    if last_used > plan.last_matured_day:
        raise RetrainError(f"Unmatured data read: day {last_used} is after the matured cutoff {plan.last_matured_day}")
    return counts


def find_champion(dataset: str, champion: str | Path | None = None) -> Path:
    if champion:
        return Path(champion)
    found = sorted((PROJECT_ROOT / "models" / "candidates").glob(f"*-{dataset}-*"))
    if not found:
        raise RetrainError(f"No champion bundle for {dataset} under models/candidates")
    return found[-1]


def fit_challenger(dataset: str, plan: WindowPlan, champion_dir: Path, cfg: dict[str, Any],
                   n_trials: int | None = None) -> dict[str, Any]:
    """Fit, calibrate and choose thresholds on the window; save the bundle under ``models/challengers/``."""
    import mlflow

    from riskstream.models.artifacts import BUNDLE_FORMAT, ModelBundle, library_versions, load_bundle
    from riskstream.models.calibration import select_calibrator
    from riskstream.models.evaluation import CostMatrix, full_evaluation, optimize_thresholds, planned_queue
    from riskstream.training import pipeline as tp

    mcfg = tp.model_config(dataset)
    tcfg = thresholds_config(dataset)
    registry = registry_for(dataset)
    cm = CostMatrix.from_config(dataset=dataset)
    champion_meta = json.loads((Path(champion_dir) / "metadata.json").read_text())
    name = cfg.get("model") or champion_meta["model_name"]
    if name not in mcfg["models"]:
        raise RetrainError(f"Model {name} is not in the model configuration")
    spec = mcfg["models"][name]
    names = registry.names(spec.get("feature_set", "full"))
    fit = load_window(dataset, plan, names, part="fit")
    val = load_window(dataset, plan, names, part="val")
    counts = check_window(plan, fit, val, cfg)
    logger.info("window %s: %s", plan.asdict(), counts)

    seed, n_jobs = int(mcfg["random_seed"]), int(mcfg["n_jobs"])
    Xtr, ytr, _ = tp._xy(fit, names)
    Xva, yva, ava = tp._xy(val, names)
    started = datetime.now(UTC)
    version = f"{started:%Y%m%d%H%M%S}-{dataset}-retrain-{name}"
    exp_id = tp._setup_mlflow(mcfg["experiment_name"])
    git = tp.git_info()
    with mlflow.start_run(experiment_id=exp_id, run_name=f"retrain-{version}") as run:
        mlflow.set_tags({"dataset": dataset, "role": "challenger", "model": name, "git_commit": str(git["commit"]),
                         "git_dirty": str(git["dirty"]), "champion_version": str(champion_meta["model_version"]),
                         "feature_version": registry.version})
        mlflow.log_params({f"window.{k}": v for k, v in plan.asdict().items()} | {f"data.{k}": v for k, v in counts.items()})
        best = tp.tune_model(name, spec, Xtr, ytr, Xva, yva, seed, n_jobs, n_trials or cfg.get("n_trials"))
        calibrator, cal_info = select_calibrator(best["val_scores"], yva, mcfg["calibration"]["methods"],
                                                 int(mcfg["calibration"]["folds"]), seed)
        p_val = calibrator.transform(best["val_scores"])
        th = optimize_thresholds(yva, p_val, ava, cm, planned_queue(tcfg["policy"]),
                                 int(tcfg["policy"]["threshold_grid_size"]))
        ev = full_evaluation(yva, p_val, ava, th, cm, mcfg["evaluation"])
        mlflow.log_params({k: str(v) for k, v in best["params"].items()})
        mlflow.log_metrics(tp._flat("val", {"pr_auc": ev["ranking"]["pr_auc"], "roc_auc": ev["ranking"]["roc_auc"],
                                            "brier": ev["calibration"]["brier"], "ece": ev["calibration"]["ece"],
                                            "cost": ev["policy"]["total_cost"]}))
        bundle_dir = PROJECT_ROOT / "models" / "challengers" / version
        metadata = {
            "bundle_format": BUNDLE_FORMAT, "model_version": version, "model_name": name, "role": "challenger",
            "estimator": best["kind"], "params": best["params"], "features": names,
            "feature_set": spec.get("feature_set", "full"), "feature_version": registry.version,
            "feature_schema_hash": registry.schema_hash(spec.get("feature_set", "full")),
            "calibration_method": calibrator.method, "decision_thresholds": asdict(th), "cost_matrix": asdict(cm),
            "dataset": dataset, "is_synthetic_data": dataset == "synthetic", "training_rows": len(fit),
            "trained_at": started.isoformat(), "mlflow_run_id": run.info.run_id, "mlflow_experiment_id": exp_id,
            "git": git, "libraries": library_versions(),
            "training_window": plan.asdict() | counts, "champion_version": champion_meta["model_version"],
            "metrics": {"val": ev["ranking"] | {"brier": ev["calibration"]["brier"]}},
            "note": "Retrained challenger. The original test split was not read. Compare with the champion on a "
                    "later window (Phase 7 part 5).",
        }
        ModelBundle(best["model"], calibrator, metadata).save(bundle_dir)
        (bundle_dir / "feature_schema.json").write_text(json.dumps(registry.schema_dict(spec.get("feature_set", "full")), indent=2))
        reloaded = load_bundle(bundle_dir, registry.schema_hash(spec.get("feature_set", "full")))
        if not np.array_equal(reloaded.predict_proba(Xva), p_val):
            raise RuntimeError("Reloaded challenger predictions differ from the in-memory model")
        mlflow.log_artifacts(str(bundle_dir), artifact_path="challenger_bundle")
    return {"version": version, "bundle": str(bundle_dir), "mlflow_run_id": run.info.run_id,
            "mlflow_experiment_id": exp_id, "model_name": name, "counts": counts, "calibration": cal_info["selected"],
            "thresholds": asdict(th),
            "val": {"pr_auc": ev["ranking"]["pr_auc"], "roc_auc": ev["ranking"]["roc_auc"],
                    "brier": ev["calibration"]["brier"], "total_cost": ev["policy"]["total_cost"]},
            "champion_version": champion_meta["model_version"], "champion_dir": str(champion_dir),
            "fit_seconds": best["fit_seconds"], "trials": best["trials"] if isinstance(best["trials"], int) else len(best["trials"])}


def tune_challenger_policy(dataset: str, bundle_dir: Path, plan: WindowPlan) -> dict[str, Any]:
    """Thresholds for the challenger from its own validation window. The test split is not read."""
    from riskstream.models.artifacts import load_bundle
    from riskstream.training.policy import run_policy_tuning

    registry = registry_for(dataset)
    bundle = load_bundle(bundle_dir)
    bundle = load_bundle(bundle_dir, registry.schema_hash(bundle.metadata.get("feature_set", "full")))
    val = load_window(dataset, plan, bundle.feature_names, part="val")
    return run_policy_tuning(dataset, bundle_dir, val_df=val,
                             tuned_on={"split": f"retrain validation days {plan.val_first_day}-{plan.val_last_day}",
                                       "as_of_day": plan.as_of_day})


def register_challenger(fit: dict[str, Any], policy_path: str, cfg: dict[str, Any]) -> dict[str, Any]:
    """Register the bundle as a new version of the dataset's MLflow model and point the challenger alias at it.

    The bundle is not an MLflow model flavour, so the registered version's source is the run's artifact directory.
    """
    from mlflow import MlflowClient

    client = MlflowClient(tracking_uri=get_settings().mlflow_tracking_uri)
    name = cfg["registry_model_name"]
    try:
        client.create_registered_model(name, description="RiskStream model bundles. Aliases mark the role.")
    except Exception:  # already exists
        pass
    mv = client.create_model_version(
        name=name, source=f"runs:/{fit['mlflow_run_id']}/challenger_bundle", run_id=fit["mlflow_run_id"],
        tags={"role": "challenger", "model_version": fit["version"], "bundle": fit["bundle"], "policy": policy_path,
              "champion": fit["champion_version"],
              "val_pr_auc": f"{fit['val']['pr_auc']:.4f}"})
    client.set_registered_model_alias(name, cfg["challenger_alias"], mv.version)
    return {"name": name, "version": int(mv.version), "alias": cfg["challenger_alias"]}


def render_report(r: dict[str, Any]) -> str:
    w, c, v = r["window"], r["fit"]["counts"], r["fit"]["val"]
    p = r["policy"]
    return "\n".join([
        f"# Retrain {r['fit']['version']}", "",
        f"Simulated time: day {w['as_of_day']}. Only matured days were read (longest chargeback delay "
        f"{w['maturity_days']} days, so data up to day {w['last_matured_day']}).", "",
        "| Window | Days | Rows | Fraud |", "|---|---|---:|---:|",
        f"| fit (negatives sampled) | {w['fit_first_day']}-{w['fit_last_day']} | {c['fit_rows']:,} | {c['fit_fraud']:,} |",
        f"| validation | {w['val_first_day']}-{w['val_last_day']} | {c['val_rows']:,} | {c['val_fraud']:,} |", "",
        f"Model `{r['fit']['model_name']}` ({r['fit']['trials']} trials, {r['fit']['fit_seconds']:.0f} s fit), calibration "
        f"`{r['fit']['calibration']}`. Champion it would replace: `{r['fit']['champion_version']}`.", "",
        f"Validation (used for selection and thresholds, so optimistic): PR-AUC {v['pr_auc']:.4f}, ROC-AUC {v['roc_auc']:.4f}, "
        f"Brier {v['brier']:.5f}, policy cost {v['total_cost']:,.0f}.",
        f"Policy thresholds: REVIEW {p['thresholds']['review']:.4f}, DECLINE {p['thresholds']['decline']:.4f}; "
        f"validation rates {json.dumps({k: round(x, 4) for k, x in p['val_rates'].items()})}.", "",
        f"MLflow: model `{r['registry']['name']}` version {r['registry']['version']}, alias `{r['registry']['alias']}`.",
        f"Bundle: `{r['fit']['bundle']}`. Policy: `{p['policy']}` (unapproved).", "",
        "**Not a promotion.** The challenger has been judged only on its own validation window. The original test split "
        "was not read. The champion comparison and the promotion rule are Phase 7 part 5. Labels are the dataset's truth "
        "for matured payments (simulation).", ""])


def write_report(result: dict[str, Any]) -> Path:
    out = PROJECT_ROOT / "reports" / "retrain"
    out.mkdir(parents=True, exist_ok=True)
    stem = result["fit"]["version"]
    (out / f"{stem}.json").write_text(json.dumps(result, indent=2, default=str))
    (out / f"{stem}.md").write_text(render_report(result))
    return out / f"{stem}.md"
