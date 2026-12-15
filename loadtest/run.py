"""Run one measured Phase 9 experiment end to end and write its evidence.

    python -m loadtest.run --workload paysim --users 1 --rate 1 --duration 60 --label smoke
    python -m loadtest.run --workload ieee   --users 5 --rate 1 --duration 300 --part 9_4_baseline --label baseline

Steps: environment snapshot (refuses to start below the free-RAM limit) -> disposable database (migrate, grant,
seed PaySim history) -> request bodies -> API on port 8100 -> sampler and stop rule -> Locust (headless) ->
server-side metrics -> correctness queries against the database -> report -> drop the database.

Reports: reports/phase_9/<part>/<UTC stamp>-<workload>-<label>/{report.json,report.md,locust_*.csv}.
API logs and request bodies stay under logs/loadtest/<tag>/ (git-ignored; bodies contain dataset rows).
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import text

from loadtest import environment
from loadtest.monitor import Sampler, bucket_delta, histogram_quantiles, parse_histograms, summarize_samples
from loadtest.safety import SafetyGuard
from loadtest.stack import PORT, Stack

ROOT = environment.ROOT
WORKLOADS = {
    "paysim": {"user": "PaySimScorer", "route": "/v1/score", "slo": "paysim_score_p95_ms"},
    "ieee": {"user": "IEEEScorer", "route": "/v1/ieee-cis/score", "slo": "ieee_score_p95_ms"},
}
PERCENTILES = ("50%", "95%", "99%")


# ----------------------------------------------------------------------------------------- pure helpers

def bodies_needed(users: int, rate: float, duration_s: int) -> int:
    """Enough fresh bodies for the offered load plus 10% and a small floor; never reused."""
    return int(math.ceil(users * rate * duration_s * 1.1)) + 20


def read_locust_stats(path: Path, name: str) -> dict[str, Any] | None:
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if row["Name"] == name:
                n, fails = int(row["Request Count"]), int(row["Failure Count"])
                return {"requests": n, "failures": fails, "successes": n - fails,
                        "success_rate": round((n - fails) / n, 5) if n else None,
                        "throughput_rps": round(float(row["Requests/s"]), 2),
                        "mean_ms": round(float(row["Average Response Time"]), 2),
                        "max_ms": round(float(row["Max Response Time"]), 2),
                        **{f"p{p.rstrip('%')}_ms": (None if row[p] == "N/A" else float(row[p])) for p in PERCENTILES}}
    return None


def read_failures(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [{"error": r["Error"], "occurrences": int(r["Occurrences"])} for r in csv.DictReader(f)]


def correctness(successes: int, persisted: int, distinct: int) -> dict[str, Any]:
    """Every 201 the client saw must be exactly one durable decision."""
    return {"acknowledged": successes, "persisted": persisted, "distinct_persisted": distinct,
            "lost_acknowledged": max(0, successes - distinct), "duplicate_persisted": persisted - distinct,
            "persisted_without_acknowledgement": max(0, distinct - successes),
            "ok": persisted == distinct and distinct >= successes}


# ----------------------------------------------------------------------------------------- live steps

def scrape(route: str) -> dict[float, float]:
    r = httpx.get(f"http://127.0.0.1:{PORT}/metrics", timeout=10, trust_env=False)
    r.raise_for_status()
    return parse_histograms(r.text, "riskstream_http_request_duration_seconds").get(route, {})


def persisted(stack: Stack, workload: str, tag: str) -> dict[str, Any]:
    engine = stack.engine()
    try:
        with engine.connect() as c:
            if workload == "paysim":
                like = f"lt{tag}\\_%"
                n, d = c.execute(text("SELECT count(*), count(DISTINCT transaction_id) FROM predictions "
                                      "WHERE transaction_id LIKE :p ESCAPE '\\'"), {"p": like}).one()
                sources = dict(c.execute(text("SELECT feature_source, count(*) FROM predictions WHERE transaction_id "
                                              "LIKE :p ESCAPE '\\' GROUP BY 1"), {"p": like}).all())
                decisions = dict(c.execute(text("SELECT decision, count(*) FROM predictions WHERE transaction_id "
                                                "LIKE :p ESCAPE '\\' GROUP BY 1"), {"p": like}).all())
                outbox = c.execute(text("SELECT count(*) FROM outbox_events WHERE payload->>'transaction_id' LIKE :p "
                                        "ESCAPE '\\'"), {"p": like}).scalar_one()
                return {"rows": n, "distinct": d, "feature_source": sources, "decisions": decisions, "outbox": outbox}
            from loadtest.payloads import ieee_scenario

            scenario = ieee_scenario(tag)
            n, d = c.execute(text("SELECT count(*), count(DISTINCT transaction_id) FROM ieee_replay_scores "
                                  "WHERE scenario_id = :s"), {"s": scenario}).one()
            decisions = dict(c.execute(text("SELECT result->>'decision', count(*) FROM ieee_replay_scores "
                                            "WHERE scenario_id = :s GROUP BY 1"), {"s": scenario}).all())
            outbox = c.execute(text("SELECT count(*) FROM outbox_events WHERE payload->>'scenario_id' = :s"),
                               {"s": scenario}).scalar_one()
            return {"rows": n, "distinct": d, "decisions": decisions, "outbox": outbox}
    finally:
        engine.dispose()


def run(args: argparse.Namespace) -> dict[str, Any]:
    cfg = environment.load_config()
    wl = WORKLOADS[args.workload]
    free = environment.verdict(environment.machine()["ram_available_mb"], cfg, args.require_free)
    if not free["may_start"] and not args.force:
        raise SystemExit(f"Not enough free RAM to start: {free}")
    tag = uuid.uuid4().hex[:10]
    stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    out = ROOT / "reports" / "phase_9" / args.part / f"{stamp}-{args.workload}-{args.label}"
    work = ROOT / "logs" / "loadtest" / tag
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    prep = [sys.executable, "-m", "loadtest.prepare", "--workload", args.workload, "--tag", tag,
            "--count", str(bodies_needed(args.users, args.rate, args.duration)), "--split", args.split,
            "--work", str(work)] + (["--keep-db"] if args.keep_db else [])
    t = time.perf_counter()
    with (work / "prepare.log").open("w", encoding="utf-8") as log:
        if subprocess.run(prep, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT).returncode != 0:
            raise SystemExit(f"Preparation failed; see {work / 'prepare.log'}")
    prepare_s = round(time.perf_counter() - t, 1)
    before = json.loads((work / "environment_before.json").read_text(encoding="utf-8"))
    report: dict[str, Any] = {"part": args.part, "label": args.label, "workload": args.workload, "tag": tag,
                              "started_at": datetime.now(UTC).isoformat(), "environment_before": before,
                              "environment_at_measurement": environment.machine(),
                              "load": {"users": args.users, "rate_per_user": args.rate, "offered_rps": args.users * args.rate,
                                       "duration_s": args.duration, "spawn_rate": args.spawn_rate},
                              "stack": {"environment": "A: host processes", "api_port": PORT,
                                        "redis_db": "14 (empty: PaySim features from PostgreSQL)",
                                        "relay": "not running (outbox rows accumulate; streaming is 9.6)"}}
    stop_reason: dict[str, str | None] = {"value": None}
    with Stack.load(work / "stack.json") as stack:
        bodies = work / "bodies.jsonl"
        report["stack"]["database"] = stack.database
        report["stack"]["prepare"] = {k: v for k, v in stack.info.items() if k != "api_overrides"} | {
            "process_seconds": prepare_s}
        report["stack"]["api_startup_s"] = stack.start_api(work)
        hist0 = scrape(wl["route"])
        locust_proc: dict[str, subprocess.Popen | None] = {"p": None}

        def trip(reason: str) -> None:
            stop_reason["value"] = reason
            p = locust_proc["p"]
            if p is not None and p.poll() is None:
                p.terminate()

        sampler = Sampler(SafetyGuard.from_config(cfg), {"api": stack.api.pid},
                          interval_s=cfg["safety"]["sample_interval_s"], on_trip=trip)
        sampler.start()
        env = dict(stack.api_env(), LOAD_BODIES=str(bodies), LOAD_API_KEY=stack.keys["scorer"],
                   LOAD_RATE_PER_USER=str(args.rate))
        cmd = [sys.executable, "-m", "locust", "-f", str(ROOT / "loadtest" / "locustfile.py"), "--headless",
               "-u", str(args.users), "-r", str(args.spawn_rate or args.users), "-t", f"{args.duration}s",
               "--host", f"http://127.0.0.1:{PORT}", "--csv", str(out / "locust"), "--only-summary",
               "--stop-timeout", "10", "--loglevel", "WARNING", wl["user"]]
        t0 = time.perf_counter()
        with (work / "locust.log").open("w", encoding="utf-8") as log:
            locust_proc["p"] = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
            sampler.watch("locust", locust_proc["p"].pid)
            locust_proc["p"].wait(timeout=args.duration + 180)
        report["load"]["wall_seconds"] = round(time.perf_counter() - t0, 1)
        time.sleep(1.5)  # let the last in-flight requests finish before the final scrape
        hist1 = scrape(wl["route"])
        sampler.stop()
        stats = read_locust_stats(out / "locust_stats.csv", wl["route"])
        report["client"] = stats
        report["failures"] = read_failures(out / "locust_failures.csv")
        report["server"] = histogram_quantiles(bucket_delta(hist0, hist1))
        report["exhausted_bodies"] = "LOAD_BODIES_EXHAUSTED" in (work / "locust.log").read_text(encoding="utf-8")
        report["resources"] = summarize_samples(sampler.samples, "api") | {
            "locust": summarize_samples(sampler.samples, "locust").get("locust"),
            "containers": sampler.container_peaks()}
        report["stopped_by_safety"] = stop_reason["value"]
        db = persisted(stack, args.workload, tag)
        report["database"] = db
        report["correctness"] = correctness(stats["successes"] if stats else 0, db["rows"], db["distinct"])
        stack.stop_api()
        report["api_log_errors"] = sum(1 for line in (work / "api.log").read_text(encoding="utf-8", errors="replace").splitlines()
                                       if " ERROR " in line or "Traceback" in line)
    report["environment_after"] = environment.machine()
    report["finished_at"] = datetime.now(UTC).isoformat()
    target = cfg["slo"][wl["slo"]]
    s = report["client"] or {}
    report["provisional_slo"] = {
        "p95_target_ms": target, "p95_client_ms": s.get("p95_ms"),
        "p95_within_target": None if s.get("p95_ms") is None else s["p95_ms"] <= target,
        "p99_target_ms": cfg["slo"]["score_p99_ms"],
        "p99_within_target": None if s.get("p99_ms") is None else s["p99_ms"] <= cfg["slo"]["score_p99_ms"],
        "success_rate_min": cfg["slo"]["success_rate_min"],
        "success_within_target": None if s.get("success_rate") is None else s["success_rate"] >= cfg["slo"]["success_rate_min"]}
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (out / "report.md").write_text(render(report), encoding="utf-8")
    print(render(report))
    print(f"Evidence: {out}")
    return report


def _fmt(v: Any, unit: str = "") -> str:
    return "n/a" if v is None else f"{v:,}{unit}" if isinstance(v, int) else f"{v:,.2f}{unit}"


def render(r: dict[str, Any]) -> str:
    c, sv, res, cor, ld = r.get("client") or {}, r.get("server") or {}, r.get("resources", {}), r["correctness"], r["load"]
    api = res.get("api", {})
    host = res.get("host", {})
    env = r["environment_at_measurement"]
    lines = [f"# Phase {r['part'].replace('_', '.', 1).split('_')[0]} run: {r['workload']} {r['label']}", "",
             f"Tag `{r['tag']}`, started {r['started_at']}. Environment A (host processes), disposable database "
             f"`{r['stack']['database']}`. {env['ram_available_mb']:,} MB RAM available when measurement started, of "
             f"{env['ram_total_mb']:,} MB; {env['cpu_logical']} logical CPUs. Preparation ran in a separate process "
             f"({r['stack']['prepare']['process_seconds']} s) that exited first.", "",
             f"Offered load: {ld['users']} user(s) x {ld['rate_per_user']} req/s = {ld['offered_rps']} req/s for "
             f"{ld['duration_s']} s.", "",
             "| Measure | Client (Locust) | Server (API histogram) |", "|---|---:|---:|",
             f"| Requests | {_fmt(c.get('requests'))} | {_fmt(sv.get('count'))} |",
             f"| Successful | {_fmt(c.get('successes'))} ({_fmt((c.get('success_rate') or 0) * 100, '%')}) | |",
             f"| Throughput | {_fmt(c.get('throughput_rps'), ' req/s')} | |",
             f"| p50 | {_fmt(c.get('p50_ms'), ' ms')} | {_fmt(sv.get('p50_ms'), ' ms')} |",
             f"| p95 | {_fmt(c.get('p95_ms'), ' ms')} | {_fmt(sv.get('p95_ms'), ' ms')} |",
             f"| p99 | {_fmt(c.get('p99_ms'), ' ms')} | {_fmt(sv.get('p99_ms'), ' ms')} |",
             f"| max | {_fmt(c.get('max_ms'), ' ms')} | |", "",
             "Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.", "",
             "| Resource | Value |", "|---|---:|",
             f"| API RSS start / end / peak | {_fmt(api.get('rss_start_mb'))} / {_fmt(api.get('rss_end_mb'))} / "
             f"{_fmt(api.get('rss_peak_mb'))} MB |",
             f"| API private bytes start / end / peak | {_fmt(api.get('private_start_mb'))} / "
             f"{_fmt(api.get('private_end_mb'))} / {_fmt(api.get('private_peak_mb'))} MB |",
             f"| API CPU mean / peak | {_fmt(api.get('cpu_mean_percent'), '%')} / {_fmt(api.get('cpu_peak_percent'), '%')} |",
             f"| Host available RAM min / mean | {_fmt(host.get('available_min_mb'))} / {_fmt(host.get('available_mean_mb'))} MB |",
             f"| Host CPU mean | {_fmt(host.get('cpu_mean_percent'), '%')} |",
             f"| Pagefile growth | {_fmt(host.get('swap_growth_mb'))} MB |", ""]
    for name, p in sorted(res.get("containers", {}).items()):
        lines.append(f"- {name}: memory peak {p['mem_peak_mb']:,} of {p['mem_limit_mb']:,} MB, CPU peak {p['cpu_peak_percent']:.1f}%")
    lines += ["", "| Correctness | Value |", "|---|---:|",
              f"| Acknowledged (201) | {cor['acknowledged']:,} |", f"| Persisted decisions | {cor['persisted']:,} |",
              f"| Lost acknowledged | **{cor['lost_acknowledged']}** |", f"| Duplicate persisted | **{cor['duplicate_persisted']}** |",
              f"| Persisted without a 201 seen by the client | {cor['persisted_without_acknowledgement']} |",
              f"| Outbox events written | {r['database'].get('outbox', 'n/a'):,} |",
              f"| Decisions | {r['database'].get('decisions')} |"]
    if r["database"].get("feature_source"):
        lines.append(f"| PaySim feature source | {r['database']['feature_source']} |")
    lines += ["", f"Failures: {r['failures'] or 'none'}. API log errors: {r['api_log_errors']}. "
              f"Stopped by safety rule: {r['stopped_by_safety'] or 'no'}. Bodies exhausted: {r['exhausted_bodies']}."]
    slo = r["provisional_slo"]
    lines += ["", f"Provisional target check (informative at this load): p95 {slo['p95_client_ms']} ms vs "
              f"{slo['p95_target_ms']} ms, success {c.get('success_rate')} vs {slo['success_rate_min']}."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workload", choices=sorted(WORKLOADS), required=True)
    ap.add_argument("--users", type=int, default=1)
    ap.add_argument("--rate", type=float, default=1.0, help="requests per second per user")
    ap.add_argument("--duration", type=int, default=60, help="seconds")
    ap.add_argument("--spawn-rate", type=float)
    ap.add_argument("--split", choices=["val", "test"], default="val", help="IEEE-CIS rows")
    ap.add_argument("--part", default="9_2_framework")
    ap.add_argument("--label", default="smoke")
    ap.add_argument("--require-free", type=float)
    ap.add_argument("--keep-db", action="store_true")
    ap.add_argument("--force", action="store_true", help="start even below the free-RAM limit (recorded)")
    args = ap.parse_args(argv)
    r = run(args)
    return 0 if r["correctness"]["ok"] and not r["stopped_by_safety"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
