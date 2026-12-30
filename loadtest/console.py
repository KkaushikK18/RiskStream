"""Phase 9.7. Run isolated console concurrency tests with optional repeated browser cycles."""

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import UTC, datetime
from uuid import uuid4

import psutil
from sqlalchemy import text
from sqlalchemy.orm import Session

from loadtest import environment
from loadtest.monitor import Sampler, summarize_samples
from loadtest.safety import SafetyGuard
from loadtest.stack import PROJECT_ROOT, Stack, database_name
from riskstream.console.access import issue

OWNER = "console-load"


def p95(values):
    return sorted(values)[math.ceil(0.95 * len(values)) - 1] if values else None


def analyze(row, targets):
    for stage in row["rounds"]:
        stage["p95_ms"] = p95(stage["elapsed_ms"])
    live, resume = row["rounds"]
    live["kind"] = "live"
    resume.update(kind="resume", target_ms=targets["reconnect_p95_ms"])
    resume["met"] = (
        resume["admitted"] == row["users"]
        and resume["p95_ms"] is not None
        and resume["p95_ms"] <= resume["target_ms"]
    )
    for key, stage in row["routes"].items():
        stage["p95_ms"] = p95(stage["elapsed_ms"])
        stage["target_ms"] = targets[key + "_p95_ms"]
        stage["met"] = (
            stage["status"] == {"200": stage["clients"]}
            and stage["p95_ms"] is not None
            and stage["p95_ms"] <= stage["target_ms"]
        )
    row["all_admitted"] = all(s["admitted"] == row["users"] for s in row["rounds"])


def fingerprint(engine, sid):
    with engine.connect() as c:
        rows = c.execute(
            text("SELECT transaction_id, result FROM ieee_replay_scores WHERE scenario_id=:sid"), {"sid": sid}
        ).all()
        return {tid: data for tid, data in rows}, c.scalar(text("SELECT count(*) FROM outbox_events"))


def available():
    return int(psutil.virtual_memory().available / 2**20)


def measure(stack, work, args, result, cfg, output):
    sid = (work / "scenario").read_text().strip()
    engine = stack.engine()
    stack.start_api(work)
    sampler = Sampler(SafetyGuard.from_config(cfg), {"api": stack.api.pid, "controller": os.getpid()})
    sampler.start()
    try:
        initial = fingerprint(engine, sid)
        if len(initial[0]) != 1024 or initial[1] != 1024:
            raise RuntimeError("Incomplete seed")
        for level in args.levels + (["browser"] if args.browser else []):
            if sampler.guard.tripped or available() < cfg["safety"]["start_min_available_mb"]:
                result["stop"] = sampler.guard.tripped or "Insufficient memory before next level"
                break
            print("Starting", level, "available MB", available(), flush=True)
            browser = level == "browser"
            with Session(engine) as session, session.begin():
                codes = [issue(session, OWNER, False, "load-analyst")]
                codes += [issue(session, OWNER, True) for _ in range(2 if browser else level)]
            module = "loadtest.console_browser" if browser else "loadtest.console_clients"
            spec = json.dumps(dict(codes=codes, scenario=sid, cycles=args.cycles, feed_only=args.feed_only))
            with subprocess.Popen(
                [sys.executable, "-m", module],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
                encoding="utf8",
            ) as child:
                sampler.watch("client", child.pid)
                deadline = time.monotonic() + 240
                while True:
                    try:
                        raw, _ = child.communicate(input=spec, timeout=1)
                        break
                    except subprocess.TimeoutExpired:
                        spec = None
                        if sampler.guard.tripped or time.monotonic() >= deadline:
                            child.kill()
                            child.wait()
                            result["stop"] = sampler.guard.tripped or "Client deadline"
                            break
            if result.get("stop"):
                break
            if child.returncode:
                raise RuntimeError(f"Client exited at {level}")
            row = json.loads(raw)
            if browser:
                row["event_to_screen_p95_ms"] = p95([c["event_to_screen_ms"] for c in row["cycles"]])
                row["target_ms"] = cfg["slo"]["event_to_screen_p95_ms"]
                row["met"] = row["event_to_screen_p95_ms"] <= row["target_ms"]
                result["browser"] = row
            else:
                analyze(row, cfg["slo"])
                result["levels"].append(row)
            output.write_text(json.dumps(result, indent=2))
            time.sleep(1)
        result["unchanged"] = fingerprint(engine, sid) == initial
        if not result["unchanged"]:
            raise RuntimeError("Stored decisions or outbox count changed")
    finally:
        sampler.stop()
        engine.dispose()
        result["resources"] = summarize_samples(sampler.samples, "api")
        result["resources"]["client"] = summarize_samples(sampler.samples, "client").get("client")
        if sampler.guard.tripped:
            result["stop"] = sampler.guard.tripped


def main():
    cfg = environment.load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", help="Reuse an explicitly retained Phase 9.7 seed")
    parser.add_argument("--keep", action="store_true", help="Retain the isolated database for another pass")
    parser.add_argument(
        "--levels",
        nargs="*",
        type=int,
        choices=list(cfg["levels"]["console_users"].values()),
        default=list(cfg["levels"]["console_users"].values()),
    )
    parser.add_argument("--feed-only", action="store_true")
    parser.add_argument("--browser", action="store_true")
    parser.add_argument("--cycles", type=int, choices=range(1, 11), default=3)
    args = parser.parse_args()
    tag = args.seed or uuid4().hex[:12]
    if not re.fullmatch("[a-f0-9]{12}", tag) or not (args.levels or args.browser):
        parser.error("Choose a valid seed and at least one workload")
    work = PROJECT_ROOT / "logs/loadtest" / tag
    if not args.seed:
        subprocess.run([sys.executable, "-m", "loadtest.console_seed", tag], check=True)
    stack = Stack.load(work / "stack.json")
    if stack.tag != tag or stack.database != database_name(tag) or not (work / "scenario").is_file():
        raise ValueError("Wrong seed")
    stack.keep = args.keep
    output = (
        PROJECT_ROOT
        / "reports/phase_9/9_7_console"
        / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + tag + ".json")
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    result = dict(
        feed_only=args.feed_only,
        tag=tag,
        levels=[],
        requested=args.levels,
        browser_requested=args.browser,
        complete=False,
    )
    print(output, flush=True)
    with stack:
        try:
            measure(stack, work, args, result, cfg, output)
            result["complete"] = not result.get("stop")
        finally:
            output.write_text(json.dumps(result, indent=2))
            if not args.keep:
                (work / "stack.json").unlink(missing_ok=True)
    print(result.get("stop") or "Finished", flush=True)
    return 0 if result["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
