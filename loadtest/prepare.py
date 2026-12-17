"""Prepare a load stack in a short-lived process, then exit so its memory is returned before measuring.

    python -m loadtest.prepare --workload paysim --tag <tag> --count 86 --work logs/loadtest/<tag>

Creates the disposable database (migrate, grant, seed PaySim history when needed), writes the request bodies
and a full environment snapshot, and saves the stack hand-over file `stack.json` (run-only keys; logs/ only).
Loading Polars, the canonical splits and the IEEE registry costs about 250 MB, which the measured run cannot
afford to keep on this laptop.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from loadtest import environment, payloads
from loadtest.stack import Stack


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--workload", choices=["paysim", "ieee"], required=True)
    ap.add_argument("--tag", required=True)
    ap.add_argument("--count", type=int, required=True)
    ap.add_argument("--split", choices=["val", "test"], default="val")
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--keep-db", action="store_true")
    ap.add_argument("--require-free", type=float)
    ap.add_argument("--scorer-rate", type=float, help="per-key rate limit for the load scorer key")
    args = ap.parse_args(argv)
    args.work.mkdir(parents=True, exist_ok=True)
    snap = environment.snapshot(args.require_free)
    (args.work / "environment_before.json").write_text(json.dumps(snap, indent=2), encoding="utf-8")
    stack = Stack.create(args.tag, paysim=args.workload == "paysim", ieee=args.workload == "ieee", keep=args.keep_db,
                         scorer_rate=args.scorer_rate)
    try:
        t = time.perf_counter()
        bodies = args.work / "bodies.jsonl"
        written = (payloads.write_paysim(bodies, args.tag, args.count) if args.workload == "paysim"
                   else payloads.write_ieee(bodies, args.tag, args.count, split=args.split))
        stack.info["bodies"] = {"written": written, "needed": args.count, "seconds": round(time.perf_counter() - t, 1)}
        stack.save(args.work / "stack.json")
    except BaseException:
        stack.close(force_drop=True)
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
