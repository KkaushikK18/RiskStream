"""Command-line entry point: ``python -m riskstream.cli <command>``."""

from __future__ import annotations

import argparse
import json
import sys
import time

from riskstream.config import dataset_config, ensure_directories, load_config, resolve_path
from riskstream.logging_config import get_logger, setup_logging

logger = get_logger("riskstream.cli")

# Datasets for the offline commands (prepare-data, build-features, train, tune-policy).
# Serving, streaming and replay stay PaySim-format only (see docs/ieee_cis.md).
OFFLINE_DATASETS = ["paysim", "synthetic", "ieee_cis"]


def cmd_generate_synthetic(args: argparse.Namespace) -> int:
    from riskstream.data import synthetic_generator as sg

    cfg = sg.SyntheticConfig.from_yaml(
        seed=args.seed, num_transactions=args.num_transactions, num_steps=args.num_steps
    )
    df = sg.generate(cfg)
    path = sg.write(df, resolve_path(dataset_config("synthetic")["raw_path"]))
    logger.info(
        "Wrote %s synthetic rows (%s fraud) to %s [seed=%d]",
        f"{len(df):,}", int(df["isFraud"].sum()), path, cfg.seed,
    )
    return 0


def cmd_prepare_data(args: argparse.Namespace) -> int:
    if args.dataset == "ieee_cis":
        from riskstream.data.ieee_cis import prepare

        out = prepare(skip_eda=args.skip_eda)
        print(json.dumps({"rows_valid": out["manifest"]["rows_valid"], "rows_rejected": out["manifest"]["rows_rejected"],
                          "splits": out["split"]["splits"]}, indent=2))
        return 0
    from riskstream.data.eda import run_eda
    from riskstream.data.ingestion import ingest, load_interim
    from riskstream.data.splitting import run_split

    t0 = time.perf_counter()
    result = ingest(args.dataset)
    lf = load_interim(args.dataset)
    if not args.skip_eda:
        eda_cfg = load_config("data")["eda"]
        run_eda(
            lf,
            resolve_path(dataset_config(args.dataset)["eda_dir"]),
            args.dataset,
            result.manifest["is_synthetic_data"],
            eda_cfg["correlation_sample_rows"],
            eda_cfg["sample_seed"],
        )
    run_split(args.dataset, lf)
    logger.info("prepare-data finished in %.1fs", time.perf_counter() - t0)
    return 0


def cmd_build_features(args: argparse.Namespace) -> int:
    if args.dataset == "ieee_cis":
        from riskstream.features.ieee_cis import run_build_features as run_ieee

        meta = run_ieee()
        print(json.dumps({k: meta[k] for k in ("rows", "train_sampled", "n_features_full", "v_selection",
                                               "seconds", "peak_rss_mb")}, indent=2))
        return 0
    from riskstream.features.offline import run_build_features

    run_build_features(args.dataset)
    return 0


def cmd_train(args: argparse.Namespace) -> int:
    from riskstream.training.pipeline import run_training

    result = run_training(
        args.dataset,
        models=args.models,
        n_trials=args.n_trials,
        run_name=args.run_name,
    )
    print(json.dumps(result, indent=2, default=str))
    return 0


def cmd_tune_policy(args: argparse.Namespace) -> int:
    from pathlib import Path

    from riskstream.config import PROJECT_ROOT
    from riskstream.training.policy import run_policy_tuning

    if args.bundle:
        bundle = Path(args.bundle)
    else:
        candidates = sorted((PROJECT_ROOT / "models" / "candidates").glob(f"*-{args.dataset}-*"))
        if not candidates:
            raise FileNotFoundError(f"No candidate bundle for {args.dataset}; run `train` first")
        bundle = candidates[-1]
    print(json.dumps(run_policy_tuning(args.dataset, bundle), indent=2))
    return 0


def _require_url(url: str | None, what: str) -> str:
    if not url:
        raise SystemExit(f"{what} is not set (see .env.example)")
    return url


def cmd_create_api_key(args: argparse.Namespace) -> int:
    from riskstream.api.security import ROLES, generate_key, hash_key

    roles = [r.strip() for r in args.roles.split(",") if r.strip()]
    bad = [r for r in roles if r not in ROLES]
    if bad:
        raise SystemExit(f"Unknown roles {bad}; choose from {list(ROLES)}")
    key = generate_key()
    entry = {"name": args.name, "roles": roles, "sha256": hash_key(key)}
    print("API key (shown once; give it to the client, do not commit it):")
    print(f"  {key}")
    print("Add this entry to the API_KEYS JSON list in .env:")
    print(f"  {json.dumps(entry)}")
    return 0


def cmd_db_upgrade(args: argparse.Namespace) -> int:
    from riskstream.config import get_settings
    from riskstream.storage.admin import upgrade

    upgrade(_require_url(get_settings().admin_database_url, "MIGRATION_DATABASE_URL / DATABASE_URL"), args.revision)
    logger.info("Database migrated to %s", args.revision)
    return 0


def cmd_seed_history(args: argparse.Namespace) -> int:
    from riskstream.config import get_settings
    from riskstream.storage.admin import admin_engine, seed_history

    url = _require_url(get_settings().admin_database_url, "MIGRATION_DATABASE_URL / DATABASE_URL")
    engine = admin_engine(url)
    try:
        print(json.dumps(seed_history(engine, args.dataset, from_step=args.from_step,
                                      until_step=args.until_step), indent=2))
    finally:
        engine.dispose()
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("riskstream.api.main:app_factory", factory=True, host=args.host, port=args.port,
                log_config=None, access_log=False, timeout_graceful_shutdown=10)
    return 0


def cmd_check_serving_parity(args: argparse.Namespace) -> int:
    from riskstream.config import AppConfig, get_settings
    from riskstream.features.registry import get_registry
    from riskstream.inference.model_loader import load_serving_model
    from riskstream.inference.predictor import ScoringService
    from riskstream.inference.serving_parity import check_serving_parity
    from riskstream.storage.database import create_db_engine

    settings, cfg = get_settings(), AppConfig.load()
    engine = create_db_engine(_require_url(settings.database_url, "DATABASE_URL"), cfg)
    registry = get_registry()
    model = load_serving_model(settings.model_bundle_path, settings.policy_path, registry, False)
    try:
        result = check_serving_parity(
            engine, model, lambda sessions: ScoringService(sessions, model, registry, cfg, "serving-parity-check"),
            args.dataset, args.start_step, args.steps, args.limit, commit=args.commit)
    finally:
        engine.dispose()
    print(json.dumps(result, indent=2, default=str))
    return 0 if result["feature_mismatches"] == 0 else 2


def cmd_delete_scored(args: argparse.Namespace) -> int:
    from riskstream.config import get_settings
    from riskstream.storage.admin import admin_engine, delete_scored

    if not args.yes:
        raise SystemExit("Refusing to delete without --yes")
    engine = admin_engine(_require_url(get_settings().admin_database_url, "MIGRATION_DATABASE_URL"))
    try:
        print(json.dumps(delete_scored(engine, from_step=args.from_step, actor="cli"), indent=2))
    finally:
        engine.dispose()
    return 0


def cmd_history_status(args: argparse.Namespace) -> int:
    from riskstream.config import get_settings
    from riskstream.data.ingestion import load_interim
    from riskstream.storage.admin import admin_engine, history_gaps, latest_stored_step

    engine = admin_engine(_require_url(get_settings().admin_database_url, "MIGRATION_DATABASE_URL"))
    try:
        latest = latest_stored_step(engine)
        gaps = history_gaps(engine, load_interim(args.dataset), latest) if latest else []
    finally:
        engine.dispose()
    print(json.dumps({"latest_stored_step": latest, "next_step": (latest or 0) + 1,
                      "steps_differing_from_dataset": gaps[:50], "gap_count": len(gaps)}, indent=2))
    return 0


def cmd_send_labels(args: argparse.Namespace) -> int:
    """Deliver simulated delayed labels for API-scored payments through POST /v1/labels."""
    import httpx

    from riskstream.config import AppConfig, get_settings
    from riskstream.data.ingestion import load_interim
    from riskstream.labels.sender import run
    from riskstream.storage.database import create_db_engine, session_factory

    settings, cfg = get_settings(), AppConfig.load()
    engine = create_db_engine(_require_url(settings.database_url, "DATABASE_URL"), cfg)
    client = None
    try:
        truth = load_interim(args.dataset).select("transaction_id", "is_fraud").collect()
        if not args.dry_run:
            key = settings.labeler_api_key
            if not key:
                raise SystemExit("LABELER_API_KEY is not set (see .env.example). Use --dry-run to only plan.")
            client = httpx.Client(base_url=settings.api_base_url, headers={"X-API-Key": key}, timeout=15.0)
        report = run(args.dataset, sessions=session_factory(engine), truth=truth, client=client,
                     epoch=cfg.simulation_epoch, from_step=args.from_step, to_step=args.to_step,
                     as_of_step=args.as_of_step, dry_run=args.dry_run)
    finally:
        if client is not None:
            client.close()
        engine.dispose()
    print(json.dumps(report, indent=2, default=str))
    bad = report.get("delivery", {})
    return 1 if (bad.get("conflict") or bad.get("error") or bad.get("rejected") or bad.get("not_found")) else 0

def cmd_monitor_performance(args: argparse.Namespace) -> int:
    """Weekly precision, recall and cost on matured labels, observed vs oracle (Phase 7 part 2)."""
    from datetime import timedelta
    from pathlib import Path

    from riskstream.config import PROJECT_ROOT, AppConfig, get_settings
    from riskstream.labels.process import LabelConfig
    from riskstream.models.evaluation import CostMatrix
    from riskstream.monitoring import performance as perf
    from riskstream.monitoring import performance_sources as src

    started = time.time()
    epoch = AppConfig.load().simulation_epoch
    meta: dict = {}
    if args.dataset == "ieee_cis":
        bundle = Path(args.bundle) if args.bundle else src.default_bundle("ieee_cis")
        policy = Path(args.policy) if args.policy else src.default_policy(bundle, "ieee_cis")
        frame, meta = src.ieee_cis_frame(bundle, policy, args.splits, epoch)
        as_of = frame["event_time"].max()
    else:
        from riskstream.data.ingestion import load_interim
        from riskstream.inference.decision_policy import DecisionPolicy
        from riskstream.labels.sender import as_of_time, latest_stored_step
        from riskstream.storage.database import create_db_engine, session_factory

        settings = get_settings()
        engine = create_db_engine(_require_url(settings.database_url, "DATABASE_URL"), AppConfig.load())
        try:
            truth = load_interim(args.dataset).select("transaction_id", "is_fraud").collect()
            with session_factory(engine)() as session:
                frame, no_truth = src.live_frame(session, truth)
                step = args.as_of_step if args.as_of_step is not None else latest_stored_step(session)
        finally:
            engine.dispose()
        if step is None:
            raise SystemExit("No API-scored payments in the database")
        as_of = as_of_time(epoch, step)
        pol = DecisionPolicy.load(Path(args.policy) if args.policy else settings.policy_path)
        meta = {"policy_version": pol.policy_version, "model_version": pol.model_version,
                "review_limit": pol.review_queue_limit, "no_ground_truth": no_truth, "as_of_step": step}
    cfg = LabelConfig.load(args.dataset)
    maturity = timedelta(hours=args.maturity_hours if args.maturity_hours is not None else cfg.chargeback.max_hours)
    cm = CostMatrix.from_config(dataset=args.dataset)
    report = perf.weekly_report(frame, epoch=epoch, as_of=as_of, maturity=maturity, cost_matrix=cm,
                                review_limit=meta.get("review_limit"), min_matured=args.min_matured)
    report["meta"] |= {"dataset": args.dataset, **{k: v for k, v in meta.items() if k != "review_limit"},
                       "runtime_seconds": round(time.time() - started, 1)}
    tag = f"-maturity{args.maturity_hours:g}h" if args.maturity_hours is not None else ""
    stem = f"{args.dataset}-{meta.get('model_version', 'live')}-{meta.get('policy_version', 'policy')}{tag}"
    out = PROJECT_ROOT / "reports" / "performance"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{stem}.json").write_text(json.dumps(report, indent=2))
    (out / f"{stem}.md").write_text(perf.render_markdown(report, f"Performance on matured labels: {stem}"))
    o = report["overall"]
    print(json.dumps({"report": str(out / f"{stem}.json"), "meta": report["meta"],
                      "overall": {k: o[k] for k in ("payments", "matured", "unmatured_excluded", "observed_payments",
                                                    "known_fraud", "review_share", "observed", "oracle", "bias")},
                      "calibration": {v: {k: x for k, x in c.items() if k != "detail"}
                                      for v, c in o["calibration"].items()}}, indent=2, default=str))
    if args.metrics_port:
        from prometheus_client import start_http_server

        from riskstream.monitoring import performance_metrics
        performance_metrics.publish(report, args.dataset)
        start_http_server(args.metrics_port, addr=get_settings().metrics_host)
        logger.info("performance gauges on port %d; Ctrl+C to stop", args.metrics_port)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    return 0


def cmd_drift_report(args: argparse.Namespace) -> int:
    """Feature, score, decision-mix and fraud-rate drift per window against a reference (Phase 7 part 3)."""
    from pathlib import Path

    from riskstream.config import PROJECT_ROOT, get_settings
    from riskstream.monitoring import drift
    from riskstream.monitoring import performance_sources as psrc
    from riskstream.monitoring.drift_sources import ieee_cis_windows

    started = time.time()
    bundle = Path(args.bundle) if args.bundle else psrc.default_bundle("ieee_cis")
    policy = Path(args.policy) if args.policy else psrc.default_policy(bundle, "ieee_cis")
    src = ieee_cis_windows(bundle, policy, args.current, window_days=args.window_days,
                           baseline_days=args.baseline_days, ref_rows=args.reference_rows)
    feats = src["features"]
    # Control: two random halves of the reference sample are the same distribution, so nothing should be flagged.
    ref_df = src["ref"]["features"].sample(fraction=1.0, shuffle=True, seed=1)
    half = len(ref_df) // 2
    control = drift.feature_drift(ref_df[:half], ref_df[half:], feats)
    control_drifted = sum(1 for c in control if c["status"] == "drifted")
    base = drift.window_report(src["ref"], src["baseline"], feats)
    windows = []
    for w in src["windows"]:
        rep = drift.window_report(src["ref"], w["block"], feats)
        windows.append({"label": w["label"], "start_day": w["start_day"], "partial": w["partial"], **rep})
    report = {"meta": src["meta"] | {"dataset": "ieee_cis", "runtime_seconds": round(time.time() - started, 1),
                                      "psi_drifted": drift.PSI_DRIFTED, "psi_moderate": drift.PSI_MODERATE},
              "control_same_distribution": {"features": len(control), "drifted": control_drifted,
                                            "max_psi": max((c["psi"] or 0.0) for c in control)},
              "baseline_vs_train": {k: base.get(k) for k in ("rows", "features_drifted", "drifted_share", "max_psi")},
              "windows": windows}
    out = PROJECT_ROOT / "reports" / "drift"
    out.mkdir(parents=True, exist_ok=True)
    stem = f"ieee_cis-{src['meta']['model_version']}-{'-'.join(args.current)}-w{args.window_days}"
    (out / f"{stem}.json").write_text(json.dumps(report, indent=2, default=str))
    (out / f"{stem}.md").write_text(drift.render_markdown(report, f"Drift: {stem}"))
    print(json.dumps({"report": str(out / f"{stem}.json"), "meta": report["meta"],
                      "control_same_distribution": report["control_same_distribution"],
                      "baseline_vs_train": report["baseline_vs_train"],
                      "windows": [{k: w.get(k) for k in ("label", "rows", "drifted_share", "max_psi")} | {
                          "score_psi": (w.get("score") or {}).get("psi")} for w in windows]}, indent=2, default=str))
    if args.metrics_port:
        from prometheus_client import start_http_server

        from riskstream.monitoring import drift_metrics
        drift_metrics.publish(report, "ieee_cis")
        start_http_server(args.metrics_port, addr=get_settings().metrics_host)
        logger.info("drift gauges on port %d; Ctrl+C to stop", args.metrics_port)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    return 0


def _apply_mlflow_uri(uri: str | None) -> None:
    if uri:
        import os

        from riskstream.config import get_settings
        os.environ["MLFLOW_TRACKING_URI"] = uri
        get_settings.cache_clear()


def _newest(dataset: str, folder: str):
    from pathlib import Path

    from riskstream.config import PROJECT_ROOT

    found = sorted((Path(PROJECT_ROOT) / "models" / folder).glob(f"*-{dataset}-*"))
    if not found:
        raise SystemExit(f"No bundle under models/{folder} for {dataset}")
    return found[-1]


def cmd_register_champion(args: argparse.Namespace) -> int:
    """Register the baseline champion bundle in MLflow with the alias `champion` (Phase 7 part 5)."""
    from pathlib import Path

    from riskstream.training import compare as cmp

    _apply_mlflow_uri(args.mlflow_uri)
    bundle = Path(args.bundle) if args.bundle else _newest(args.dataset, "candidates")
    print(json.dumps(cmp.register_champion(args.dataset, bundle), indent=2))
    return 0


def cmd_compare_models(args: argparse.Namespace) -> int:
    """Score champion and challenger on one matured window and apply the promotion rule (Phase 7 part 5)."""
    from pathlib import Path

    from riskstream.config import AppConfig, get_settings
    from riskstream.storage.database import create_db_engine, session_factory
    from riskstream.training import compare as cmp

    _apply_mlflow_uri(args.mlflow_uri)
    champ_version = cmp.current_champion(args.dataset)
    if args.champion:
        champion = Path(args.champion)
    elif champ_version is not None and (champ_version.tags or {}).get("bundle"):
        champion = Path(champ_version.tags["bundle"])
    else:
        champion = _newest(args.dataset, "candidates")
    challenger = Path(args.challenger) if args.challenger else _newest(args.dataset, "challengers")
    result = cmp.compare(args.dataset, champion, challenger, as_of_day=args.as_of_day)
    report = cmp.write_report(result)
    evaluation_id = None
    if not args.no_db:
        settings = get_settings()
        engine = create_db_engine(_require_url(settings.database_url, "DATABASE_URL"), AppConfig.load())
        try:
            with session_factory(engine)() as session:
                evaluation_id = cmp.record_evaluation(session, result)
                session.commit()
        finally:
            engine.dispose()
    print(json.dumps({"report": str(report), "decision": result["decision"], "failed_gates": result["failed_gates"],
                      "evaluation_id": evaluation_id, "window": result["window"],
                      "cost": {"champion": result["champion"]["total_cost"], "challenger": result["challenger"]["total_cost"]},
                      "bootstrap": result["bootstrap"], "gates": [{k: g[k] for k in ("name", "passed", "value", "threshold")}
                                                                  for g in result["gates"]]}, indent=2, default=str))
    return 0


def cmd_promote_model(args: argparse.Namespace) -> int:
    """Make a passed challenger the registered champion, with a named approver (Phase 7 part 5)."""
    from pathlib import Path

    from riskstream.config import AppConfig, get_settings
    from riskstream.storage.database import create_db_engine, session_factory
    from riskstream.training import compare as cmp

    _apply_mlflow_uri(args.mlflow_uri)
    challenger = Path(args.challenger) if args.challenger else _newest(args.dataset, "challengers")
    settings = get_settings()
    engine = create_db_engine(_require_url(settings.database_url, "DATABASE_URL"), AppConfig.load())
    try:
        with session_factory(engine)() as session:
            try:
                record = cmp.promote(session, args.dataset, challenger, args.approved_by, evaluation_id=args.evaluation_id)
            except cmp.ComparisonError as exc:
                session.rollback()
                print(f"REFUSED: {exc}")
                return 2
            session.commit()
    finally:
        engine.dispose()
    print(json.dumps(record, indent=2))
    print("Serving is unchanged: activating the new champion in the API is a separate step (Phase 8).")
    return 0


def cmd_run_flow(args: argparse.Namespace) -> int:
    """Run a Prefect flow on the host, in ephemeral mode (no Prefect server). Phase 7 part 4."""
    import os

    if args.mlflow_uri:
        os.environ["MLFLOW_TRACKING_URI"] = args.mlflow_uri
        from riskstream.config import get_settings
        get_settings.cache_clear()
    if args.flow == "retrain":
        from riskstream.flows.retrain import retrain_flow

        result = retrain_flow(dataset=args.dataset, as_of_day=args.as_of_day, champion=args.champion,
                              n_trials=args.n_trials)
        print(json.dumps({"report": result["report"], "challenger": result["fit"]["version"],
                          "window": result["window"], "counts": result["fit"]["counts"],
                          "val": result["fit"]["val"], "policy": result["policy"]["policy"],
                          "registry": result["registry"]}, indent=2, default=str))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="riskstream")
    sub = p.add_subparsers(dest="command", required=True)

    g = sub.add_parser("generate-synthetic", help="Write deterministic synthetic raw data")
    g.add_argument("--seed", type=int)
    g.add_argument("--num-transactions", type=int)
    g.add_argument("--num-steps", type=int)
    g.set_defaults(func=cmd_generate_synthetic)

    d = sub.add_parser("prepare-data", help="Ingest, validate, run EDA and split a dataset")
    d.add_argument("--dataset", default="paysim", choices=OFFLINE_DATASETS)
    d.add_argument("--skip-eda", action="store_true")
    d.set_defaults(func=cmd_prepare_data)

    f = sub.add_parser("build-features", help="Point-in-time feature tables for each split")
    f.add_argument("--dataset", default="paysim", choices=OFFLINE_DATASETS)
    f.set_defaults(func=cmd_build_features)

    t = sub.add_parser("train", help="Train, tune, calibrate and evaluate models")
    t.add_argument("--dataset", default="paysim", choices=OFFLINE_DATASETS)
    t.add_argument("--models", nargs="*", help="Subset of models from configs/model.yaml")
    t.add_argument("--n-trials", type=int, help="Override tuning trials per model")
    t.add_argument("--run-name", help="MLflow parent run name")
    t.set_defaults(func=cmd_train)

    pol = sub.add_parser("tune-policy", help="Choose decision thresholds for a saved model (no retraining)")
    pol.add_argument("--dataset", default="paysim", choices=OFFLINE_DATASETS)
    pol.add_argument("--bundle", help="Model bundle directory (default: newest candidate for the dataset)")
    pol.set_defaults(func=cmd_tune_policy)

    k = sub.add_parser("create-api-key", help="Generate an API key and its API_KEYS entry")
    k.add_argument("--name", required=True)
    k.add_argument("--roles", required=True, help="Comma-separated: scorer,reader,labeler")
    k.set_defaults(func=cmd_create_api_key)

    u = sub.add_parser("db-upgrade", help="Apply database migrations")
    u.add_argument("--revision", default="head")
    u.set_defaults(func=cmd_db_upgrade)

    sh = sub.add_parser("seed-history", help="Backfill historical transactions for behavioral features")
    sh.add_argument("--dataset", default="paysim", choices=["paysim", "synthetic"])
    sh.add_argument("--from-step", type=int)
    sh.add_argument("--until-step", type=int)
    sh.set_defaults(func=cmd_seed_history)

    sv = sub.add_parser("serve", help="Run the scoring API with uvicorn")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8000)
    sv.set_defaults(func=cmd_serve)

    sp = sub.add_parser("check-serving-parity", help="Score dataset rows through the service and compare with offline")
    sp.add_argument("--dataset", default="paysim", choices=["paysim", "synthetic"])
    sp.add_argument("--start-step", type=int, help="Default: the step after the latest stored one")
    sp.add_argument("--steps", type=int, default=1)
    sp.add_argument("--limit", type=int)
    sp.add_argument("--commit", action="store_true",
                    help="Keep the scored rows (default: roll back so the check is repeatable)")
    sp.set_defaults(func=cmd_check_serving_parity)

    ds = sub.add_parser("delete-scored", help="Delete API-scored rows at step >= N (backfill untouched)")
    ds.add_argument("--from-step", type=int, required=True)
    ds.add_argument("--yes", action="store_true", help="Required: confirms the deletion")
    ds.set_defaults(func=cmd_delete_scored)

    hs = sub.add_parser("history-status", help="Latest stored step and any gaps versus the dataset")
    hs.add_argument("--dataset", default="paysim", choices=["paysim", "synthetic"])
    hs.set_defaults(func=cmd_history_status)

    sl = sub.add_parser("send-labels", help="Deliver simulated delayed labels for API-scored payments (Phase 7)")
    sl.add_argument("--dataset", default="paysim", choices=["paysim", "synthetic"])
    sl.add_argument("--from-step", type=int, help="First step to label (default: all scored)")
    sl.add_argument("--to-step", type=int, help="Last step to label (default: all scored)")
    sl.add_argument("--as-of-step", type=int,
                    help="Simulated 'now': send only labels known by the end of this step "
                         "(default: the latest scored step). Run again with a later step to deliver more.")
    sl.add_argument("--dry-run", action="store_true", help="Plan and summarize; send nothing")
    sl.set_defaults(func=cmd_send_labels)
    mp = sub.add_parser("monitor-performance",
                        help="Weekly precision, recall and cost on matured labels, observed vs oracle (Phase 7)")
    mp.add_argument("--dataset", default="ieee_cis", choices=["ieee_cis", "paysim"])
    mp.add_argument("--bundle", help="ieee_cis: model bundle directory (default: newest candidate)")
    mp.add_argument("--policy", help="Policy file (default: newest of the configured policy version for the bundle)")
    mp.add_argument("--splits", nargs="+", default=["val", "test"], choices=["train", "val", "test"],
                    help="ieee_cis: splits to score, in time order")
    mp.add_argument("--as-of-step", type=int, help="paysim: simulated 'now' (default: latest scored step)")
    mp.add_argument("--maturity-hours", type=float,
                    help="Hours after which a payment counts as matured (default: the dataset's longest chargeback delay)")
    mp.add_argument("--min-matured", type=int, default=200,
                    help="Weeks with fewer matured payments show counts only (default 200)")
    mp.add_argument("--metrics-port", type=int, help="Serve the results as Prometheus gauges on this port")
    mp.set_defaults(func=cmd_monitor_performance)
    dr = sub.add_parser("drift-report",
                        help="Feature, score and decision drift per window against training data (Phase 7)")
    dr.add_argument("--dataset", default="ieee_cis", choices=["ieee_cis"])
    dr.add_argument("--bundle", help="Model bundle directory (default: newest candidate)")
    dr.add_argument("--policy", help="Policy file (default: newest of the configured policy version)")
    dr.add_argument("--current", nargs="+", default=["val", "test"], choices=["val", "test"],
                    help="Splits whose time-ordered windows are compared (default val test)")
    dr.add_argument("--window-days", type=int, default=7, help="Window length in days (default 7)")
    dr.add_argument("--baseline-days", type=int, default=14,
                    help="First days of the current splits used as the score/decision reference (default 14)")
    dr.add_argument("--reference-rows", type=int, default=50000, help="Training rows sampled as the feature reference")
    dr.add_argument("--metrics-port", type=int, help="Serve the results as Prometheus gauges on this port")
    dr.set_defaults(func=cmd_drift_report)
    rf = sub.add_parser("run-flow", help="Run a Prefect flow on the host, no server needed (Phase 7)")
    rf.add_argument("flow", choices=["retrain"])
    rf.add_argument("--dataset", default="ieee_cis", choices=["ieee_cis"])
    rf.add_argument("--as-of-day", type=int,
                    help="Simulated 'now' in dataset days (default: the day after the last day of data)")
    rf.add_argument("--champion", help="Champion bundle directory (default: newest candidate)")
    rf.add_argument("--n-trials", type=int, help="Override the tuning trials of the model")
    rf.add_argument("--mlflow-uri", help="MLflow tracking URI (the host flow needs a reachable one, e.g. the local "
                                         "sqlite file when the MLflow container is stopped)")
    rf.set_defaults(func=cmd_run_flow)
    rc = sub.add_parser("register-champion", help="Register the baseline champion bundle in MLflow (Phase 7)")
    rc.add_argument("--dataset", default="ieee_cis", choices=["ieee_cis"])
    rc.add_argument("--bundle", help="Champion bundle directory (default: newest candidate)")
    rc.add_argument("--mlflow-uri")
    rc.set_defaults(func=cmd_register_champion)
    cm_ = sub.add_parser("compare-models", help="Compare champion and challenger on a matured window; apply the "
                                                 "promotion rule; record the evaluation (Phase 7)")
    cm_.add_argument("--dataset", default="ieee_cis", choices=["ieee_cis"])
    cm_.add_argument("--champion", help="Default: the registered champion, else the newest candidate")
    cm_.add_argument("--challenger", help="Default: the newest bundle under models/challengers")
    cm_.add_argument("--as-of-day", type=int, help="Simulated clock (default: end of data + the maturity delay)")
    cm_.add_argument("--no-db", action="store_true", help="Do not write a model_evaluations row")
    cm_.add_argument("--mlflow-uri")
    cm_.set_defaults(func=cmd_compare_models)
    pm = sub.add_parser("promote-model", help="Promote a challenger that passed its evaluation; needs an approver (Phase 7)")
    pm.add_argument("--dataset", default="ieee_cis", choices=["ieee_cis"])
    pm.add_argument("--challenger", help="Default: the newest bundle under models/challengers")
    pm.add_argument("--approved-by", required=True, help="Who approves the promotion")
    pm.add_argument("--evaluation-id", type=int, help="Default: the latest evaluation of this challenger")
    pm.add_argument("--mlflow-uri")
    pm.set_defaults(func=cmd_promote_model)

    from riskstream.inference.release_cli import register as register_rollout
    from riskstream.streaming.cli_commands import register as register_streaming

    register_rollout(sub)

    register_streaming(sub)
    from riskstream.console.access import pair
    from riskstream.console.runner import run as run_console

    pairing = sub.add_parser("console-pair", help="Issue a single-use console pairing code")
    pairing.add_argument("--owner", required=True)
    pairing.add_argument("--viewer", action="store_true")
    pairing.add_argument("--analyst", help="Grant investigation access under this analyst ID")
    pairing.set_defaults(func=pair)
    sub.add_parser("run-console", help="Run the durable IEEE replay producer").set_defaults(func=run_console)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging()
    ensure_directories()
    try:
        return int(args.func(args))
    except Exception:
        logger.exception("Command %s failed", args.command)
        return 1


if __name__ == "__main__":
    sys.exit(main())
