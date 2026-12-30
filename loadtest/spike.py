"""Phase 9.8 PaySim stress, spike and in-process recovery."""

import argparse
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from uuid import uuid4

import psutil

from loadtest import environment
from loadtest.ladder import GaugeWatcher
from loadtest.monitor import Sampler
from loadtest.safety import SafetyGuard
from loadtest.stack import PORT, Stack

ROOT = environment.ROOT


def plan_for(cfg, trial, diagnostic=False):
    d = cfg["durations_s"]
    rates = cfg["levels"]["api_rps"]
    steps = [
        (name, rates["stress" if name == "spike" else "baseline"], seconds if trial else d[name])
        for name, seconds in [("warm_up", 10), ("baseline", 15), ("spike", 30), ("recovery", 30)]
    ]
    if diagnostic:
        steps = [
            (name, rate, duration) for (name, rate, _), duration in zip(steps, (30, 30, 60, 120), strict=True)
        ]
    return dict(
        diagnostic=diagnostic,
        steps=steps,
        trial=trial,
        host=f"http://127.0.0.1:{PORT}",
        concurrency=128,
        timeout=cfg["ladder"]["client_timeout_s"],
        rules=cfg["ladder"]["stable"],
        target=cfg["slo"]["paysim_score_p95_ms"],
        p99_target=cfg["slo"]["score_p99_ms"],
        scorer_limit=cfg["ladder"]["scorer_rate_limit_per_s"],
    )


def run(trial, diagnostic):
    cfg = environment.load_config()
    plan = plan_for(cfg, trial, diagnostic)
    count = sum(rate * seconds for _, rate, seconds in plan["steps"])
    tag = uuid4().hex[:10]
    work = ROOT / "logs/loadtest" / tag
    out = ROOT / "reports/phase_9/9_8_spike" / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + tag)
    print(work, out, flush=True)
    minimum = cfg["safety"]["start_min_available_mb"]
    if psutil.virtual_memory().available < minimum * 2**20:
        raise SystemExit("Insufficient RAM before preparation")
    work.mkdir(parents=True)
    (work / "plan.json").write_text(json.dumps(plan))
    subprocess.run(
        [
            sys.executable,
            "-m",
            "loadtest.prepare",
            "--workload",
            "paysim",
            "--tag",
            tag,
            "--work",
            str(work),
            "--count",
            str(count),
            "--scorer-rate",
            str(plan["scorer_limit"]),
        ],
        check=True,
    )
    with Stack.load(work / "stack.json") as stack:
        if stack.info["bodies"]["written"] != count:
            raise ValueError("Need one fresh payment per scheduled request")
        stack.start_api(work)
        if psutil.virtual_memory().available < minimum * 2**20:
            raise SystemExit("Insufficient RAM before load")
        guard = SafetyGuard.from_config(cfg)
        sampler = Sampler(guard, {"api": stack.api.pid}, docker_every=60)
        watcher = GaugeWatcher(sampler.t0, interval_s=2)
        sampler.start()
        watcher.start()
        stop = None
        try:
            with subprocess.Popen(
                [sys.executable, "-m", "loadtest.spike_client", str(work)],
                env=dict(stack.api_env(), LOAD_API_KEY=stack.keys["scorer"]),
            ) as child:
                sampler.watch("locust", child.pid)
                deadline = time.monotonic() + sum(s for _, _, s in plan["steps"]) + 90
                try:
                    while child.poll() is None:
                        if guard.tripped or time.monotonic() > deadline:
                            stop = guard.tripped or "Client deadline"
                            break
                        time.sleep(0.25)
                finally:
                    if child.poll() is None:
                        child.terminate()
                        child.wait()
        finally:
            watcher.stop()
            sampler.stop()
        stop = stop or guard.tripped or (f"Client exit {child.returncode}" if child.returncode else None)
        print(stop or "Reconciling", flush=True)
        stack.stop_api()
        from loadtest.spike_summary import summarize

        report = summarize(work, stack, plan, stop, sampler, watcher)
        out.mkdir(parents=True)
        (out / "summary.json").write_text(json.dumps(report, indent=2) + "\n")
        print(report["integrity"], report["recovery"], flush=True)
    (work / "stack.json").unlink(missing_ok=True)
    return (
        0
        if report["complete"]
        and report["integrity"]["ok"]
        and report["phases"]["baseline"]["pass"]
        and report["recovery"]
        else 1
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--trial", action="store_true")
    group.add_argument("--diagnostic", action="store_true")
    args = parser.parse_args()
    raise SystemExit(run(args.trial, args.diagnostic))
