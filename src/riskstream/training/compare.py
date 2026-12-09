"""Champion/challenger comparison and promotion (Phase 7 part 5, ADR 0018).

``compare`` scores both models on one matured window that is later than both validation windows, applies the
promotion rule in ``configs/promotion.yaml`` (written before the first comparison) and returns the full evidence.
``record_evaluation`` stores it in ``model_evaluations``. ``promote`` moves the MLflow aliases only for a passed
evaluation against the current champion and a named approver. Nothing here changes what the API serves.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import polars as pl
import yaml

from riskstream.config import CONFIG_DIR, PROJECT_ROOT, dataset_config, get_settings, load_config
from riskstream.logging_config import get_logger
from riskstream.training import retrain as rt

logger = get_logger(__name__)


class ComparisonError(RuntimeError):
    """The comparison cannot be made, or a promotion is refused. The message says why."""


# ----------------------------------------------------------------------------------------------- the rule

def load_rule(dataset: str, path: Path | None = None) -> tuple[dict[str, Any], str]:
    """The promotion rule for ``dataset`` and the SHA-256 (first 16 hex) of the whole file."""
    p = path or (CONFIG_DIR / "promotion.yaml")
    sha = hashlib.sha256(Path(p).read_bytes()).hexdigest()[:16]
    cfg = load_config("promotion") if path is None else yaml.safe_load(Path(p).read_text(encoding="utf-8"))
    if dataset not in cfg:
        raise ComparisonError(f"No promotion rule for {dataset}")
    return cfg[dataset], sha


def tuning_end_day(meta: dict[str, Any], dataset: str) -> int:
    """Last day a model's fitting or tuning could have seen: the retrain validation end, or the dataset's val split."""
    tw = meta.get("training_window")
    if tw and "val_last_day" in tw:
        return int(tw["val_last_day"])
    return int(dataset_config(dataset)["split"]["val_end_day"])


def plan_comparison_window(champion_meta: dict, challenger_meta: dict, dataset: str, rule: dict[str, Any], *,
                           maturity_days: int, last_data_day: int, as_of_day: int | None) -> dict[str, int]:
    first = max(tuning_end_day(champion_meta, dataset), tuning_end_day(challenger_meta, dataset)) + 1
    as_of = int(as_of_day) if as_of_day is not None else last_data_day + 1 + maturity_days
    last = min(as_of - maturity_days - 1, last_data_day)
    if last - first + 1 < int(rule["window"]["min_days"]):
        raise ComparisonError(
            f"Comparison window days {first}-{last} is shorter than {rule['window']['min_days']} days "
            f"(as_of_day={as_of}, maturity {maturity_days} days); advance the clock or wait for more data")
    return {"first_day": first, "last_day": last, "as_of_day": as_of, "maturity_days": maturity_days}


# ------------------------------------------------------------------------------------------- evaluation

def _day_expr() -> pl.Expr:
    return rt._day()  # noqa: SLF001


def load_comparison_frame(dataset: str, window: dict[str, int], names: list[str]) -> pl.DataFrame:
    cols = list(dict.fromkeys(["transaction_id", "event_time_s", "amount", "is_fraud", *names]))
    return (rt._scan_all(dataset).with_columns(_day_expr())  # noqa: SLF001
            .filter((pl.col("day") >= window["first_day"]) & (pl.col("day") <= window["last_day"]))
            .select([*cols, "day"]).sort("event_time_s").collect())


def evaluate_model(frame: pl.DataFrame, bundle: Any, policy: Any, cm: Any, eval_cfg: dict[str, Any]) -> dict[str, Any]:
    """Metrics of one model (with its own policy thresholds) on the window, plus per-day total cost."""
    from riskstream.models.evaluation import calibration_metrics, ranking_metrics
    from riskstream.monitoring.performance import decision_cost
    from riskstream.monitoring.performance_sources import decide_all

    X = frame.select(bundle.feature_names).to_numpy().astype(np.float32, copy=False)
    p = bundle.predict_proba(X).astype(np.float64)
    y = frame["is_fraud"].to_numpy().astype(np.int8)
    amount = frame["amount"].to_numpy().astype(np.float64)
    day = frame["day"].to_numpy()
    dec = decide_all(p, policy)
    rk = ranking_metrics(y, p, eval_cfg["precision_at_k"], eval_cfg["recall_at_fpr"])
    cal = calibration_metrics(y.astype(float), p, int(eval_cfg["calibration_bins"]))
    total = decision_cost(dec, y, amount, cm)
    days = np.unique(day)
    per_day = np.array([decision_cost(dec[day == d], y[day == d], amount[day == d], cm)["total_cost"] for d in days])
    fraud = y == 1
    stopped = (dec != "APPROVE") & fraud
    n = len(y)
    return {
        "model_version": bundle.model_version, "policy_version": policy.policy_version,
        "thresholds": {"review": policy.review_threshold, "decline": policy.decline_threshold},
        "review_queue_limit": policy.review_queue_limit,
        "pr_auc": float(rk["pr_auc"]), "roc_auc": float(rk["roc_auc"]),
        "brier": float(cal["brier"]), "ece": float(cal["ece"]),
        "total_cost": float(total["total_cost"]), "cost_components": {k: float(v) for k, v in total.items() if k != "total_cost"},
        "cost_per_payment": float(total["total_cost"]) / n,
        "rates": {"approve": float((dec == "APPROVE").mean()), "review": float((dec == "REVIEW").mean()),
                  "decline": float((dec == "DECLINE").mean())},
        "fraud": {"cases": int(fraud.sum()), "approved": int(((dec == "APPROVE") & fraud).sum()),
                  "reviewed": int(((dec == "REVIEW") & fraud).sum()), "declined": int(((dec == "DECLINE") & fraud).sum()),
                  "amount_stopped_share": float(amount[stopped].sum() / amount[fraud].sum()) if fraud.any() else None},
        "days": [int(d) for d in days], "_per_day_cost": per_day,
    }


def day_block_bootstrap(champion_days: np.ndarray, challenger_days: np.ndarray, *, resamples: int, seed: int,
                        confidence: float) -> dict[str, Any]:
    """Paired bootstrap over days of ``champion cost - challenger cost`` (positive = challenger cheaper).

    One-sided: ``lower_bound`` is the (1 - confidence) quantile of the resampled difference.
    """
    a, b = np.asarray(champion_days, dtype=float), np.asarray(challenger_days, dtype=float)
    if a.shape != b.shape or a.size == 0:
        raise ComparisonError("Per-day costs must be paired and non-empty")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, a.size, size=(resamples, a.size))
    diff = a[idx].sum(axis=1) - b[idx].sum(axis=1)
    return {"observed_difference": float(a.sum() - b.sum()), "lower_bound": float(np.quantile(diff, 1 - confidence)),
            "upper_bound": float(np.quantile(diff, confidence)), "share_of_resamples_better": float((diff > 0).mean()),
            "resamples": int(resamples), "days": int(a.size), "confidence": float(confidence), "seed": int(seed)}


def apply_gates(champion: dict[str, Any], challenger: dict[str, Any], boot: dict[str, Any], rule: dict[str, Any],
                same_feature_version: bool) -> list[dict[str, Any]]:
    g = rule["gates"]
    rel = (champion["total_cost"] - challenger["total_cost"]) / champion["total_cost"]
    limit = challenger["review_queue_limit"]
    gates = [
        {"name": "cost_improvement", "passed": bool(rel >= g["cost"]["min_relative_improvement"]), "value": rel,
         "threshold": g["cost"]["min_relative_improvement"],
         "detail": "relative reduction of total policy cost against the champion"},
        {"name": "cost_significance", "passed": bool(boot["lower_bound"] > 0), "value": boot["lower_bound"], "threshold": 0.0,
         "detail": f"one-sided {g['cost']['confidence']:.0%} lower bound of (champion cost - challenger cost), day-block bootstrap"},
        {"name": "review_queue_within_limit",
         "passed": bool(limit is not None and challenger["rates"]["review"] <= limit) if g["review_queue"]["within_limit"] else True,
         "value": challenger["rates"]["review"], "threshold": limit,
         "detail": "challenger REVIEW share on the window against its policy's queue limit (a policy without a limit fails)"},
        {"name": "calibration",
         "passed": bool(challenger["ece"] <= g["calibration"]["max_ece"]
                        and challenger["ece"] <= champion["ece"] + g["calibration"]["max_worse_than_champion"]),
         "value": challenger["ece"], "threshold": min(g["calibration"]["max_ece"],
                                                       champion["ece"] + g["calibration"]["max_worse_than_champion"]),
         "detail": "challenger ECE: absolute ceiling and not worse than the champion's by more than the margin"},
        {"name": "ranking", "passed": bool(challenger["pr_auc"] >= champion["pr_auc"] - g["ranking"]["max_pr_auc_drop"]),
         "value": challenger["pr_auc"] - champion["pr_auc"], "threshold": -g["ranking"]["max_pr_auc_drop"],
         "detail": "challenger PR-AUC minus champion PR-AUC"},
        {"name": "feature_version", "passed": bool(same_feature_version or not g["features"]["same_feature_version"]),
         "value": None, "threshold": None, "detail": "challenger uses the champion's feature version"},
    ]
    return gates


def compare(dataset: str, champion_dir: Path, challenger_dir: Path, *, as_of_day: int | None = None,
            rule_path: Path | None = None, maturity_days: int | None = None) -> dict[str, Any]:
    """Score both models on the comparison window and apply the rule. Returns JSON-ready evidence."""
    from riskstream.features.offline import registry_for
    from riskstream.inference.decision_policy import DecisionPolicy
    from riskstream.labels.process import LabelConfig
    from riskstream.models.artifacts import load_bundle
    from riskstream.models.evaluation import CostMatrix
    from riskstream.monitoring.performance_sources import default_policy
    from riskstream.training import pipeline as tp

    rule, rule_sha = load_rule(dataset, rule_path)
    registry = registry_for(dataset)
    metas = {k: json.loads((Path(d) / "metadata.json").read_text()) for k, d in
             (("champion", champion_dir), ("challenger", challenger_dir))}
    if metas["champion"]["model_version"] == metas["challenger"]["model_version"]:
        raise ComparisonError("The champion and the challenger are the same model")
    if maturity_days is None:
        maturity_days = int(-(-LabelConfig.load(dataset).chargeback.max_hours // 24))
    first, last_data = rt.data_day_range(dataset)
    window = plan_comparison_window(metas["champion"], metas["challenger"], dataset, rule, maturity_days=maturity_days,
                                    last_data_day=last_data, as_of_day=as_of_day)
    bundles, policies = {}, {}
    for role, d in (("champion", champion_dir), ("challenger", challenger_dir)):
        b = load_bundle(d)
        bundles[role] = load_bundle(d, registry.schema_hash(b.metadata.get("feature_set", "full")))
        policies[role] = DecisionPolicy.load(default_policy(Path(d), dataset))
    names = list(dict.fromkeys([*bundles["champion"].feature_names, *bundles["challenger"].feature_names]))
    frame = load_comparison_frame(dataset, window, names)
    fraud_cases = int(frame["is_fraud"].sum())
    if fraud_cases < int(rule["window"]["min_fraud"]):
        raise ComparisonError(f"Only {fraud_cases} fraud cases in the comparison window (minimum {rule['window']['min_fraud']})")
    cm = CostMatrix.from_config(dataset=dataset)
    eval_cfg = tp.model_config(dataset)["evaluation"]
    ev = {role: evaluate_model(frame, bundles[role], policies[role], cm, eval_cfg) for role in ("champion", "challenger")}
    c = rule["gates"]["cost"]
    boot = day_block_bootstrap(ev["champion"]["_per_day_cost"], ev["challenger"]["_per_day_cost"],
                               resamples=int(c["resamples"]), seed=int(c["seed"]), confidence=float(c["confidence"]))
    for e in ev.values():
        e.pop("_per_day_cost")
    same_fv = metas["champion"]["feature_version"] == metas["challenger"]["feature_version"]
    gates = apply_gates(ev["champion"], ev["challenger"], boot, rule, same_fv)
    passed = all(x["passed"] for x in gates)
    failed = [x["name"] for x in gates if not x["passed"]]
    return {
        "dataset": dataset, "decision": "promotable" if passed else "rejected", "passed": passed,
        "failed_gates": failed, "gates": gates, "rule_sha256_16": rule_sha,
        "window": window | {"rows": len(frame), "fraud": fraud_cases, "days": len(ev["champion"]["days"])},
        "champion": ev["champion"], "challenger": ev["challenger"], "bootstrap": boot,
        "champion_bundle": str(champion_dir), "challenger_bundle": str(challenger_dir),
        "created_at": datetime.now(UTC).isoformat(),
        "caveats": ["Costs use the dataset truth (simulation oracle); production needs shadow mode (Phase 8).",
                    "Both models are scored offline on one simulated period."],
    }


def render_report(r: dict[str, Any]) -> str:
    w, ch, cn, b = r["window"], r["champion"], r["challenger"], r["bootstrap"]
    rows = [("PR-AUC", "pr_auc", "{:.4f}"), ("ROC-AUC", "roc_auc", "{:.4f}"), ("Brier", "brier", "{:.5f}"),
            ("ECE", "ece", "{:.5f}"), ("total policy cost", "total_cost", "{:,.0f}"),
            ("cost per payment", "cost_per_payment", "{:.4f}")]
    L = [f"# Champion vs challenger: {r['decision'].upper()}", "",
         f"Champion `{ch['model_version']}` (policy {ch['policy_version']}). Challenger `{cn['model_version']}` "
         f"(policy {cn['policy_version']}). Rule `{r['rule_sha256_16']}`.", "",
         f"Window: days {w['first_day']}-{w['last_day']} ({w['days']} days, {w['rows']:,} payments, {w['fraud']:,} fraud), "
         f"simulated clock day {w['as_of_day']}. Both models are later than their own tuning windows' end.", "",
         "| | champion | challenger |", "|---|---:|---:|"]
    L += [f"| {lab} | {fmt.format(ch[k])} | {fmt.format(cn[k])} |" for lab, k, fmt in rows]
    L += [f"| approve / review / decline | {ch['rates']['approve']:.2%} / {ch['rates']['review']:.2%} / {ch['rates']['decline']:.2%} "
          f"| {cn['rates']['approve']:.2%} / {cn['rates']['review']:.2%} / {cn['rates']['decline']:.2%} |",
          f"| fraud approved / reviewed / declined | {ch['fraud']['approved']} / {ch['fraud']['reviewed']} / {ch['fraud']['declined']} "
          f"| {cn['fraud']['approved']} / {cn['fraud']['reviewed']} / {cn['fraud']['declined']} |", "",
          f"Cost difference (champion minus challenger): {b['observed_difference']:,.0f}; one-sided {b['confidence']:.0%} lower "
          f"bound {b['lower_bound']:,.0f}; the challenger was cheaper in {b['share_of_resamples_better']:.1%} of "
          f"{b['resamples']:,} day-block resamples.", "", "## Gates", "", "| Gate | Result | Value | Threshold |", "|---|---|---:|---:|"]
    for g in r["gates"]:
        v = "" if g["value"] is None else f"{g['value']:.5g}"
        t = "" if g["threshold"] is None else f"{g['threshold']:.5g}"
        L.append(f"| {g['name']} | {'pass' if g['passed'] else '**FAIL**'} | {v} | {t} |")
    L += ["", f"**Decision: {r['decision']}.**" + (f" Failed: {', '.join(r['failed_gates'])}." if r["failed_gates"] else ""), "",
          *[f"- {c}" for c in r["caveats"]], ""]
    return "\n".join(L)


def write_report(r: dict[str, Any]) -> Path:
    out = PROJECT_ROOT / "reports" / "comparison"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"{r['challenger']['model_version']}-vs-{r['champion']['model_version']}"
    (out / f"{stem}.json").write_text(json.dumps(r, indent=2, default=str))
    (out / f"{stem}.md").write_text(render_report(r))
    return out / f"{stem}.md"


# ------------------------------------------------------------------------------------------- the database

def record_evaluation(session: Any, r: dict[str, Any], actor: str = "compare-models") -> int:
    """Insert a ``model_evaluations`` row (passed or not) and an audit event. Returns the row id."""
    from riskstream.storage.database import utcnow
    from riskstream.storage.models import ModelEvaluationRow
    from riskstream.storage.repositories.events import add_audit_event

    w = r["window"]
    row = ModelEvaluationRow(
        champion_version=r["champion"]["model_version"], challenger_version=r["challenger"]["model_version"],
        dataset_ref=f"{r['dataset']} days {w['first_day']}-{w['last_day']} as_of_day {w['as_of_day']}",
        passed=bool(r["passed"]), result=json.loads(json.dumps(r, default=str)))
    session.add(row)
    session.flush()
    add_audit_event(session, "model_evaluated", actor, r["challenger"]["model_version"],
                    {"evaluation_id": row.id, "passed": r["passed"], "failed_gates": r["failed_gates"],
                     "champion": r["champion"]["model_version"], "rule_sha256_16": r["rule_sha256_16"], "at": utcnow().isoformat()})
    return int(row.id)


# ------------------------------------------------------------------------------------------- the registry

def _client():
    from mlflow import MlflowClient

    return MlflowClient(tracking_uri=get_settings().mlflow_tracking_uri)


def find_version(client: Any, name: str, model_version: str) -> Any | None:
    """The registered MLflow version whose bundle is ``model_version`` (matched on tags, newest first)."""
    for v in sorted(client.search_model_versions(f"name='{name}'"), key=lambda x: int(x.version), reverse=True):
        t = v.tags or {}
        if t.get("model_version") == model_version or (t.get("bundle") and Path(t["bundle"]).name == model_version):
            return v
    return None


def current_champion(dataset: str, rule: dict[str, Any] | None = None) -> Any | None:
    rule = rule or load_rule(dataset)[0]
    try:
        return _client().get_model_version_by_alias(rule["registry_model_name"], rule["champion_alias"])
    except Exception:
        return None


def register_champion(dataset: str, bundle_dir: Path) -> dict[str, Any]:
    """Register the baseline champion in MLflow with the alias ``champion``. Idempotent for the same bundle."""
    import mlflow

    from riskstream.models.artifacts import load_bundle
    from riskstream.monitoring.performance_sources import default_policy
    from riskstream.training import pipeline as tp

    rule, _ = load_rule(dataset)
    client = _client()
    meta = json.loads((Path(bundle_dir) / "metadata.json").read_text())
    existing = current_champion(dataset, rule)
    if existing is not None:
        if (existing.tags or {}).get("model_version") == meta["model_version"]:
            return {"name": rule["registry_model_name"], "version": int(existing.version), "alias": rule["champion_alias"],
                    "already_registered": True}
        raise ComparisonError(f"A different champion is already registered (version {existing.version}); promote instead")
    load_bundle(bundle_dir)  # fails early on a broken bundle
    exp_id = tp._setup_mlflow(tp.model_config(dataset)["experiment_name"])  # noqa: SLF001
    with mlflow.start_run(experiment_id=exp_id, run_name=f"register-champion-{meta['model_version']}") as run:
        mlflow.set_tags({"dataset": dataset, "role": "champion", "model_version": meta["model_version"]})
        mlflow.log_artifacts(str(bundle_dir), artifact_path="champion_bundle")
    try:
        client.create_registered_model(rule["registry_model_name"], description="RiskStream model bundles. Aliases mark the role.")
    except Exception:
        pass
    policy = str(default_policy(Path(bundle_dir), dataset))
    mv = client.create_model_version(name=rule["registry_model_name"], source=f"runs:/{run.info.run_id}/champion_bundle",
                                     run_id=run.info.run_id,
                                     tags={"role": "champion", "model_version": meta["model_version"],
                                           "bundle": str(bundle_dir), "policy": policy})
    client.set_registered_model_alias(rule["registry_model_name"], rule["champion_alias"], mv.version)
    return {"name": rule["registry_model_name"], "version": int(mv.version), "alias": rule["champion_alias"],
            "already_registered": False}


def promote(session: Any, dataset: str, challenger_dir: Path, approved_by: str, *,
            evaluation_id: int | None = None) -> dict[str, Any]:
    """Make the challenger the registered champion. Refuses unless every precondition of ADR 0018 holds."""
    from sqlalchemy import select

    from riskstream.monitoring.performance_sources import default_policy
    from riskstream.storage.database import utcnow
    from riskstream.storage.models import ModelEvaluationRow
    from riskstream.storage.repositories.events import add_audit_event

    rule, _ = load_rule(dataset)
    approver = (approved_by or "").strip()
    if rule["promotion"]["requires_approver"] and not approver:
        raise ComparisonError("A promotion needs a named approver (--approved-by)")
    meta = json.loads((Path(challenger_dir) / "metadata.json").read_text())
    version = meta["model_version"]
    client = _client()
    name = rule["registry_model_name"]
    champ = current_champion(dataset, rule)
    if champ is None:
        raise ComparisonError("No champion is registered; run register-champion first")
    champ_version = (champ.tags or {}).get("model_version")
    if champ_version == version:
        raise ComparisonError("This model is already the champion")

    q = select(ModelEvaluationRow).where(ModelEvaluationRow.challenger_version == version)
    q = q.where(ModelEvaluationRow.id == evaluation_id) if evaluation_id is not None else q.order_by(ModelEvaluationRow.id.desc())
    ev = session.execute(q).scalars().first()
    if ev is None:
        raise ComparisonError(f"No evaluation of {version}; run compare-models first")
    if not ev.passed:
        raise ComparisonError(f"Evaluation {ev.id} did not pass (failed gates: {ev.result.get('failed_gates')}); "
                              "a rejected challenger cannot be promoted")
    if ev.champion_version != champ_version:
        raise ComparisonError(f"Evaluation {ev.id} compared against {ev.champion_version}, but the registered champion is "
                              f"{champ_version}; run compare-models again")
    cv = find_version(client, name, version)
    if cv is None:
        raise ComparisonError(f"{version} is not registered in MLflow ({name}); run the retrain flow first")

    policy_src = default_policy(Path(challenger_dir), dataset)
    pol = json.loads(Path(policy_src).read_text())
    now = utcnow()
    pol["approval"] = {"status": "approved", "approved_by": approver, "approved_at": now.isoformat(),
                       "evaluation_id": ev.id, "derived_from": Path(policy_src).name,
                       "note": "Approved with the promotion. Activation in serving is a separate step (Phase 8)."}
    approved = Path(policy_src).with_name(Path(policy_src).stem + "-approved.json")
    approved.write_text(json.dumps(pol, indent=2))

    client.set_registered_model_alias(name, rule["previous_alias"], champ.version)
    client.set_registered_model_alias(name, rule["champion_alias"], cv.version)
    try:
        client.delete_registered_model_alias(name, rule["challenger_alias"])
    except Exception:
        pass
    client.set_model_version_tag(name, cv.version, "role", "champion")
    client.set_model_version_tag(name, cv.version, "model_version", version)
    client.set_model_version_tag(name, champ.version, "role", "previous-champion")

    record = {"dataset": dataset, "promoted": version, "previous_champion": champ_version, "evaluation_id": ev.id,
              "approved_by": approver, "approved_at": now.isoformat(), "mlflow": {"name": name, "champion_version": int(cv.version),
                                                                                   "previous_version": int(champ.version)},
              "approved_policy": str(approved), "serving_changed": False}
    out = PROJECT_ROOT / "models" / "promotions"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{now:%Y%m%d%H%M%S}-{version}.json").write_text(json.dumps(record, indent=2))
    add_audit_event(session, "model_promoted", approver, version,
                    {"evaluation_id": ev.id, "previous_champion": champ_version, "approved_policy": str(approved),
                     "mlflow_version": int(cv.version)})
    return record
