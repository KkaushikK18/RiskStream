"""Phase 9.5 progressive load: one API, one database, offered load raised level by level until it is unstable.

    python -m loadtest.ladder --workload paysim
    python -m loadtest.ladder --workload ieee --levels 10,25,50,100

Rules are in configs/load.yaml (`ladder`), written before the first 9.5 run:
* each level runs its own Locust process for warm_up_s + measure_s; only requests that START inside the measured
  window count, and the server histograms are scraped at the window's start and end;
* open model: users = offered / per_user_rps, each user on its own exponential schedule;
* a level is stable when success >= 99%, successful throughput >= 95% of offered and client p95 <= the provisional
  target; after the listed levels the ladder keeps multiplying by extend_factor while stable, up to max_rps;
* the first unstable level is measured completely, then the ladder stops. The safety rule stops it at once.

Bodies: the dataset rows are written once and reused in a cycle with unique ids (`<id>_L<level>p<pass>`), because
the ladder needs more requests than PaySim's test period has rows. IEEE-CIS features do not depend on the id.
PaySim features read account history from PostgreSQL, so a reused payment also sees its earlier copies; the work
per request is the same kind (one history query per payment) but the feature values differ from training. This is
recorded in the report.
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import threading
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

from loadtest import environment
from loadtest.monitor import (
    Sampler,
    bucket_delta,
    container_summary,
    histogram_quantiles,
    parse_values,
    summarize_samples,
)
from loadtest.run import (
    WORKLOADS,
    correctness,
    exact_quantiles,
    ieee_stages,
    persisted,
    read_request_errors,
    scrape,
)
from loadtest.safety import SafetyGuard
from loadtest.stack import PORT, Stack

ROOT = environment.ROOT
GAUGES = ("riskstream_http_inflight_requests", "riskstream_db_pool_checked_out", "riskstream_load_shed_total",
          "riskstream_rate_limited_total", "riskstream_dependency_errors_total")
MAX_BODIES = {"paysim": 68_526, "ieee": 83_654}   # PaySim test-period rows; IEEE-CIS validation rows


# ----------------------------------------------------------------------------------------- pure rules

def next_level(levels_done: list[int], listed: list[int], factor: float, max_rps: int) -> int | None:
    """The next offered rate: the next listed level, then x factor (rounded to 5) while under max_rps."""
    if len(levels_done) < len(listed):
        return listed[len(levels_done)]
    nxt = int(round(levels_done[-1] * factor / 5) * 5)
    return nxt if nxt <= max_rps else None


def users_for(rate: float, per_user_rps: float) -> int:
    return max(1, math.ceil(rate / per_user_rps))


def window_stats(log: list[tuple[float, float, bool, str]], start: float, end: float) -> dict[str, Any]:
    """Client numbers for requests that started in [start, end) (epoch seconds)."""
    inside = [r for r in log if start <= r[0] < end]
    ok = [ms for _, ms, good, _ in inside if good]
    errors: dict[str, int] = {}
    for _, _, good, err in inside:
        if not good:
            errors[err or "unknown"] = errors.get(err or "unknown", 0) + 1
    span = end - start
    out: dict[str, Any] = {"requests": len(inside), "successes": len(ok), "errors": errors,
                           "success_rate": round(len(ok) / len(inside), 5) if inside else None,
                           "throughput_rps": round(len(ok) / span, 2) if span > 0 else None,
                           "offered_observed_rps": round(len(inside) / span, 2) if span > 0 else None}
    if ok:
        out |= {k: v for k, v in exact_quantiles(ok).items() if k != "count"}
    return out


def first_minute(log: list[tuple[float, float, bool, str]], start: float) -> dict[str, Any]:
    ok = [ms for s, ms, good, _ in log if start <= s < start + 60 and good]
    return exact_quantiles(ok) if ok else {"count": 0}


def stability(stats: dict[str, Any], offered: float, target_p95: float, rules: dict[str, Any]) -> dict[str, Any]:
    checks = {
        "success_rate": (stats.get("success_rate") or 0) >= rules["min_success_rate"],
        "throughput": (stats.get("throughput_rps") or 0) >= rules["min_throughput_ratio"] * offered,
        "p95": stats.get("p95_ms") is not None and stats["p95_ms"] <= target_p95,
    }
    if not rules.get("p95_within_provisional_target", True):
        checks.pop("p95")
    return {"stable": all(checks.values()), "checks": checks}


def capacity(levels):
    """Only completed windows can establish a passing or failing rate."""
    full = [lv for lv in levels if not lv.get("partial")]
    return (max((lv["offered_rps"] for lv in full if lv["stability"]["stable"]), default=None),
            next((lv["offered_rps"] for lv in full if not lv["stability"]["stable"]), None))


def gauge_window(points: list[tuple[float, dict[str, float]]], start: float, end: float) -> dict[str, Any]:
    """Max of gauges and increase of counters over the points whose time lies in [start, end]."""
    inside = [v for t, v in points if start <= t <= end]
    if not inside:
        return {}
    out = {"inflight_max": max(v["riskstream_http_inflight_requests"] for v in inside),
           "inflight_mean": round(sum(v["riskstream_http_inflight_requests"] for v in inside) / len(inside), 1),
           "db_pool_checked_out_max": max(v["riskstream_db_pool_checked_out"] for v in inside)}
    for name in ("riskstream_load_shed_total", "riskstream_rate_limited_total", "riskstream_dependency_errors_total"):
        out[name.removeprefix("riskstream_").removesuffix("_total") + "_increase"] = inside[-1][name] - inside[0][name]
    return out


# ----------------------------------------------------------------------------------------- live

class GaugeWatcher(threading.Thread):
    """Scrapes the API's /metrics every `interval_s`; times are seconds since the sampler's t0."""

    def __init__(self, t0: float, interval_s: float = 5.0) -> None:
        super().__init__(daemon=True, name="gauge-watcher")
        self.t0, self.interval_s, self.points = t0, interval_s, []
        self._stop = threading.Event()

    def run(self) -> None:
        with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", trust_env=False, timeout=5) as c:
            while not self._stop.is_set():
                try:
                    self.points.append((round(time.monotonic() - self.t0, 1), parse_values(c.get("/metrics").text, GAUGES)))
                except httpx.HTTPError:
                    pass
                self._stop.wait(self.interval_s)

    def stop(self) -> None:
        self._stop.set()
        self.join(timeout=10)


def run_level(stack: Stack, wl: dict, work: Path, index: int, rate: int, offset: int, lines: int, cfg: dict,
              sampler: Sampler, watcher: GaugeWatcher, stop: dict) -> dict[str, Any]:
    lc = cfg["ladder"]
    warm, measure = lc["warm_up_s"], lc["measure_s"]
    users = users_for(rate, lc["per_user_rps"])
    log_path = work / f"requests_L{index}.csv"
    env = dict(stack.api_env(), LOAD_BODIES=str(work / "bodies.jsonl"), LOAD_API_KEY=stack.keys["scorer"],
               LOAD_RATE_PER_USER=str(lc["per_user_rps"]), LOAD_ARRIVALS="poisson", LOAD_REQUEST_LOG=str(log_path),
               LOAD_TIMEOUT_S=str(lc["client_timeout_s"]), LOAD_CYCLE="1", LOAD_ID_SUFFIX=f"L{index}",
               LOAD_BODY_OFFSET=str(offset), LOAD_BODY_LINES=str(lines))
    cmd = [sys.executable, "-m", "locust", "-f", str(ROOT / "loadtest" / "locustfile.py"), "--headless",
           "-u", str(users), "-r", str(max(1, users // 5)), "-t", f"{warm + measure}s",
           "--host", f"http://127.0.0.1:{PORT}", "--only-summary", "--stop-timeout", str(lc["client_timeout_s"]),
           "--loglevel", "WARNING", wl["user"]]
    wall0, mono0 = time.time(), time.monotonic() - sampler.t0
    with (work / f"locust_L{index}.log").open("w", encoding="utf-8") as log:
        proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
        stop["proc"] = proc
        sampler.watch("locust", proc.pid)
        deadline = time.monotonic() + warm
        while time.monotonic() < deadline and proc.poll() is None:
            time.sleep(0.5)
        h0 = scrape(wl["route"])
        proc.wait(timeout=warm + measure + 120)
        wall_end = time.time()
        h1 = scrape(wl["route"])
    stop["proc"] = None
    entries = read_request_errors(log_path)
    # A level stopped early (safety rule) is measured over the part that ran, not divided by the full window.
    m_start = wall0 + warm
    m_end = min(wall0 + warm + measure, max(m_start, wall_end - lc["client_timeout_s"] if stop["reason"] else wall_end))
    stats = window_stats(entries, m_start, m_end)
    samples, containers = sampler.window(mono0 + warm, mono0 + warm + measure)
    res = summarize_samples(samples, "api") | {"locust": summarize_samples(samples, "locust").get("locust"),
                                               "containers": container_summary(containers)}
    target = cfg["slo"][wl["slo"]]
    return {"index": index, "offered_rps": rate, "users": users, "body_offset": offset, "requests_logged": len(entries),
            "measured_seconds": round(max(0.0, m_end - m_start), 1), "partial": m_end - m_start < measure - 1,
            "client": stats, "first_measured_minute": first_minute(entries, m_start),
            "warm_up_client": window_stats(entries, wall0, m_start),
            "server": histogram_quantiles(bucket_delta(h0["route"], h1["route"])),
            "gauges": gauge_window(watcher.points, mono0 + warm, mono0 + warm + measure),
            "resources": res, "stability": stability(stats, rate, target, lc["stable"]),
            "locust_exit": proc.returncode}


def ladder(args: argparse.Namespace) -> dict[str, Any]:
    cfg = environment.load_config()
    lc = cfg["ladder"]
    if args.trial:
        lc |= {"warm_up_s": 15, "measure_s": 45, "max_rps": 0}
    wl = WORKLOADS[args.workload]
    listed = [int(x) for x in args.levels.split(",")] if args.levels else lc["levels_rps"]
    free = environment.verdict(environment.machine()["ram_available_mb"], cfg)
    if not free["may_start"]:
        raise SystemExit(f"Not enough free RAM to start: {free}")
    tag = uuid.uuid4().hex[:10]
    stamp = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}"
    out = (ROOT / "reports" / "phase_9" / "9_5_progressive" / ("trial" if args.trial else "")
           / f"{stamp}-{args.workload}-ladder")
    work = ROOT / "logs" / "loadtest" / tag
    out.mkdir(parents=True, exist_ok=True)
    work.mkdir(parents=True, exist_ok=True)
    per_level = lc["warm_up_s"] + lc["measure_s"]
    need = min(MAX_BODIES[args.workload], int(sum(listed) * per_level * 1.1))
    prep = [sys.executable, "-m", "loadtest.prepare", "--workload", args.workload, "--tag", tag, "--count", str(need),
            "--work", str(work), "--scorer-rate", str(lc["scorer_rate_limit_per_s"])]
    t = time.perf_counter()
    with (work / "prepare.log").open("w", encoding="utf-8") as log:
        if subprocess.run(prep, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT).returncode != 0:
            raise SystemExit(f"Preparation failed; see {work / 'prepare.log'}")
    report: dict[str, Any] = {
        "part": "9_5_progressive", "workload": args.workload, "tag": tag, "started_at": datetime.now(UTC).isoformat(),
        "rules": lc | {"provisional_p95_ms": cfg["slo"][wl["slo"]]},
        "environment_before": json.loads((work / "environment_before.json").read_text(encoding="utf-8")),
        "environment_at_measurement": environment.machine(), "prepare_seconds": round(time.perf_counter() - t, 1),
        "stack": {"environment": "A: host processes", "api_port": PORT, "redis_db": "14 (empty: PaySim features from PostgreSQL)",
                  "relay": "not running (outbox rows accumulate in the disposable database)",
                  "scorer_rate_limit_per_s": lc["scorer_rate_limit_per_s"]},
        "levels": []}
    stop: dict[str, Any] = {"reason": None, "proc": None}
    with Stack.load(work / "stack.json") as stack:
        lines = stack.info["bodies"]["written"]
        report["stack"] |= {"database": stack.database, "bodies": stack.info["bodies"], "api_startup_s": stack.start_api(work)}

        def trip(reason: str) -> None:
            stop["reason"] = reason
            p = stop.get("proc")
            if p is not None and p.poll() is None:
                p.terminate()

        sampler = Sampler(SafetyGuard.from_config(cfg), {"api": stack.api.pid}, on_trip=trip)
        sampler.start()
        watcher = GaugeWatcher(sampler.t0)
        watcher.start()
        offset, done = 0, []
        while (rate := next_level(done, listed, lc["extend_factor"], lc["max_rps"])) is not None:
            print(f"level {len(done) + 1}: {rate} req/s offered for {per_level} s", flush=True)
            level = run_level(stack, wl, work, len(done) + 1, rate, offset, lines, cfg, sampler, watcher, stop)
            report["levels"].append(level)
            offset += level["requests_logged"]
            done.append(rate)
            c = level["client"]
            print(f"  -> ok {c['successes']}/{c['requests']} throughput {c['throughput_rps']} p50 {c.get('p50_ms')} "
                  f"p95 {c.get('p95_ms')} p99 {c.get('p99_ms')} stable {level['stability']}", flush=True)
            (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
            if stop["reason"] or level["partial"] or not level["stability"]["stable"]:
                break
        watcher.stop()
        sampler.stop()
        report["server_stages_all_levels"] = (None if args.workload == "paysim" else ieee_stages(stack, tag))
        db = persisted(stack, args.workload, tag)
        successes = sum(len([1 for e in read_request_errors(work / f"requests_L{i + 1}.csv") if e[2]])
                        for i in range(len(report["levels"])))
        report["database"] = db
        report["correctness"] = correctness(successes, db["rows"], db["distinct"])
        report["bodies_reused"] = offset > lines
        stack.stop_api()
        report["api_log_errors"] = sum(1 for line in (work / "api.log").read_text(encoding="utf-8", errors="replace").splitlines()
                                       if " ERROR " in line or "Traceback" in line)
    report["stopped_by_safety"] = stop["reason"]
    report["highest_stable_rps"], report["first_unstable"] = capacity(report["levels"])
    report["environment_after"] = environment.machine()
    report["finished_at"] = datetime.now(UTC).isoformat()
    (out / "report.json").write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    (out / "report.md").write_text(render(report), encoding="utf-8")
    print(render(report))
    print(f"Evidence: {out}")
    return report


def _f(v: Any, nd: int = 1) -> str:
    return "n/a" if v is None else f"{v:,.{nd}f}" if isinstance(v, float) else f"{v:,}"


def render(r: dict[str, Any]) -> str:
    rules = r["rules"]
    env = r["environment_at_measurement"]
    lines = [f"# Phase 9.5 progressive load: {r['workload']}", "",
             f"Tag `{r['tag']}`, started {r['started_at']}. Environment A (host processes), one API process, disposable "
             f"database `{r['stack']['database']}`. {env['ram_available_mb']:,} MB RAM available when measurement started. "
             f"Each level: {rules['warm_up_s']} s warm-up (excluded) + {rules['measure_s']} s measured, open model at "
             f"{rules['per_user_rps']} req/s per user. Load scorer key limit {r['stack']['scorer_rate_limit_per_s']:,} req/s.", "",
             "| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | "
             "Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |",
             "|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|"]
    for lv in r["levels"]:
        c, s, g, res = lv["client"], lv["server"], lv["gauges"], lv["resources"]
        pg = res["containers"].get("riskstream-postgres-1", {})
        lines.append(
            f"| {lv['offered_rps']} | {lv['users']} | {c['successes']:,} / {c['requests']:,} | "
            f"{_f((c['success_rate'] or 0) * 100, 2)}% | {_f(c['throughput_rps'], 2)} | "
            f"{_f(c.get('p50_ms'))} / {_f(c.get('p95_ms'))} / {_f(c.get('p99_ms'))} / {_f(c.get('max_ms'), 0)} | "
            f"{_f(s.get('p50_ms'))} / {_f(s.get('p95_ms'))} / {_f(s.get('p99_ms'))} | "
            f"{_f(res.get('api', {}).get('cpu_mean_percent'))}% | {_f(pg.get('cpu_mean_percent'))}% | "
            f"{_f(g.get('inflight_max'), 0)} | {_f(g.get('db_pool_checked_out_max'), 0)} | "
            f"{'partial' if lv.get('partial') else 'yes' if lv['stability']['stable'] else 'NO ' + str([k for k, ok in lv['stability']['checks'].items() if not ok])} |")
    lines += ["", "CPU percentages are of one core (the API is one Python process; 100% means one core is busy).", ""]
    errs = {lv["offered_rps"]: lv["client"]["errors"] for lv in r["levels"] if lv["client"]["errors"]}
    lines.append(f"Errors in measured windows: {errs or 'none'}.")
    lines.append(f"Load shed / rate limited increases: "
                 f"{[(lv['offered_rps'], lv['gauges'].get('load_shed_increase'), lv['gauges'].get('rate_limited_increase')) for lv in r['levels']]}.")
    cor = r["correctness"]
    lines += ["", f"**Highest stable level: {r['highest_stable_rps']} req/s. First unstable: {r['first_unstable']}.** "
                  f"Stopped by safety rule: {r['stopped_by_safety'] or 'no'}.", "",
              f"Correctness over all levels: {cor['acknowledged']:,} acknowledged, {cor['persisted']:,} stored; "
              f"lost {cor['lost_acknowledged']}, duplicate {cor['duplicate_persisted']}, stored without a 201 seen by "
              f"the client {cor['persisted_without_acknowledgement']}. Outbox events: {r['database']['outbox']:,}. "
              f"API log errors: {r['api_log_errors']}. Bodies reused with new ids: {r['bodies_reused']}."]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workload", choices=sorted(WORKLOADS), required=True)
    ap.add_argument("--levels", help="comma-separated offered req/s (default: configs/load.yaml)")
    ap.add_argument("--trial", action="store_true",
                    help="tooling check: 15 s warm-up + 45 s per level, no extension, reported under 9_5_progressive/trial")
    r = ladder(ap.parse_args(argv))
    return 0 if r["correctness"]["ok"] and not r["stopped_by_safety"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
