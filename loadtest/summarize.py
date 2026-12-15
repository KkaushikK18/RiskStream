"""Combine the runs of one Phase 9 part into a table, pooled percentiles and a spread check.

    python -m loadtest.summarize 9_4_baseline

Reads every `reports/phase_9/<part>/<run>/report.json` directly under the part folder (runs moved into
subfolders such as `superseded_*` or `invalid_*` are excluded) and the per-request logs under
`logs/loadtest/<tag>/requests.csv`. Pooled percentiles use every request of every run (nearest rank).
Writes `reports/phase_9/<part>/summary.json` and `summary.md`.
"""

from __future__ import annotations

import json
import statistics
import sys
from typing import Any

from loadtest.environment import REPORTS, ROOT, load_config
from loadtest.run import exact_quantiles, read_request_log


def load_runs(part: str) -> list[dict[str, Any]]:
    runs = []
    for f in sorted((REPORTS / part).glob("*/report.json")):
        r = json.loads(f.read_text(encoding="utf-8"))
        r["_dir"] = f.parent.name
        runs.append(r)
    return runs


def per_minute_p95(log: list[tuple[float, float, bool]]) -> list[float]:
    if not log:
        return []
    t0, buckets = log[0][0], {}
    for s, ms, _ in log:
        buckets.setdefault(int((s - t0) // 60), []).append(ms)
    return [exact_quantiles(v)["p95_ms"] for _, v in sorted(buckets.items()) if len(v) >= 50]


def summarize(part: str, label_prefix: str = "baseline") -> dict[str, Any]:
    cfg = load_config()
    out: dict[str, Any] = {"part": part, "datasets": {}}
    for workload in ("paysim", "ieee"):
        runs = [r for r in load_runs(part) if r["workload"] == workload and r["label"].startswith(label_prefix)]
        if not runs:
            continue
        pooled, rows = [], []
        for r in runs:
            log = read_request_log(ROOT / "logs" / "loadtest" / r["tag"] / "requests.csv")
            pooled += [ms for _, ms, ok in log if ok]
            c, sv, res = r["client"], r["server"], r["resources"]
            rows.append({"run": r["_dir"], "label": r["label"], "requests": c["requests"], "successes": c["successes"],
                         "throughput_rps": c["throughput_rps"], "client": {k: c[k] for k in ("p50_ms", "p95_ms", "p99_ms", "max_ms")},
                         "server": {k: sv.get(k) for k in ("p50_ms", "p95_ms", "p99_ms")},
                         "per_minute_p95_ms": per_minute_p95(log),
                         "overlapped_share": (r.get("arrivals") or {}).get("overlapped_share"),
                         "available_mb_at_start": r["environment_at_measurement"]["ram_available_mb"],
                         "available_min_mb": res["host"]["available_min_mb"], "swap_growth_mb": res["host"]["swap_growth_mb"],
                         "host_cpu_mean": res["host"]["cpu_mean_percent"], "api_cpu_mean": res["api"]["cpu_mean_percent"],
                         "api_private_mb": [res["api"]["private_start_mb"], res["api"]["private_end_mb"]],
                         "stages": r.get("server_stages"), "lost": r["correctness"]["lost_acknowledged"],
                         "duplicate": r["correctness"]["duplicate_persisted"], "outbox": r["database"]["outbox"],
                         "safety_stop": r["stopped_by_safety"], "decisions": r["database"]["decisions"]})
        slo = cfg["slo"]
        target = slo["paysim_score_p95_ms" if workload == "paysim" else "ieee_score_p95_ms"]
        pq = exact_quantiles(pooled)
        p95s = [row["client"]["p95_ms"] for row in rows]
        out["datasets"][workload] = {
            "runs": rows, "pooled_client": pq,
            "requests": sum(r["requests"] for r in rows), "successes": sum(r["successes"] for r in rows),
            "p95_between_runs": {"min": min(p95s), "max": max(p95s), "spread_ms": max(p95s) - min(p95s),
                                 "mean": round(statistics.mean(p95s), 1)},
            "targets": {"p95_ms": target, "p99_ms": slo["score_p99_ms"], "success_rate": slo["success_rate_min"]},
            "verdict": {"p95_within": pq["p95_ms"] <= target, "every_run_p95_within": max(p95s) <= target,
                        "p99_within": pq["p99_ms"] <= slo["score_p99_ms"],
                        "success_within": sum(r["successes"] for r in rows) / sum(r["requests"] for r in rows)
                        >= slo["success_rate_min"],
                        "correctness": all(r["lost"] == 0 and r["duplicate"] == 0 and r["outbox"] == r["successes"]
                                           and not r["safety_stop"] for r in rows)}}
    return out


def render(s: dict[str, Any]) -> str:
    lines = [f"# {s['part']} summary", ""]
    names = {"paysim": "PaySim (`POST /v1/score`)", "ieee": "IEEE-CIS (`POST /v1/ieee-cis/score`)"}
    for workload, d in s["datasets"].items():
        pq, v, t = d["pooled_client"], d["verdict"], d["targets"]
        lines += [f"## {names[workload]}", "",
                  "| Run | OK / requests | Throughput | Client p50 / p95 / p99 | Server p50 / p95 / p99 | p95 per minute | Free RAM start / min | Lost / dup |",
                  "|---|---|---:|---|---|---|---|---|"]
        for r in d["runs"]:
            c, sv = r["client"], r["server"]
            lines.append(f"| [{r['label']}]({r['run']}/report.md) | {r['successes']:,} / {r['requests']:,} | "
                         f"{r['throughput_rps']} req/s | {c['p50_ms']:g} / {c['p95_ms']:g} / {c['p99_ms']:g} ms | "
                         f"{sv['p50_ms']:g} / {sv['p95_ms']:g} / {sv['p99_ms']:g} ms | "
                         f"{', '.join(f'{x:g}' for x in r['per_minute_p95_ms'])} | "
                         f"{r['available_mb_at_start']} / {r['available_min_mb']} MB | {r['lost']} / {r['duplicate']} |")
        lines += ["", f"Pooled over {pq['count']:,} successful requests: p50 **{pq['p50_ms']:g} ms**, "
                      f"p95 **{pq['p95_ms']:g} ms**, p99 **{pq['p99_ms']:g} ms**, max {pq['max_ms']:g} ms. "
                      f"Run-to-run p95 ranged {d['p95_between_runs']['min']:g}–{d['p95_between_runs']['max']:g} ms.", "",
                  f"Provisional targets: p95 ≤ {t['p95_ms']} ms **{'met' if v['p95_within'] else 'missed'}** pooled"
                  f" ({'met' if v['every_run_p95_within'] else 'missed'} in every run); p99 ≤ {t['p99_ms']} ms "
                  f"**{'met' if v['p99_within'] else 'missed'}**; success ≥ {t['success_rate']:.0%} "
                  f"**{'met' if v['success_within'] else 'missed'}**; correctness **{'passed' if v['correctness'] else 'FAILED'}**.", ""]
        stages = [r["stages"] for r in d["runs"] if r["stages"]]
        if stages:
            lines += ["Server time by stage (median of the runs' values):", "",
                      "| Stage | p50 | p95 | p99 |", "|---|---:|---:|---:|"]
            for name in stages[0]:
                vals = [st[name] for st in stages if name in st]
                med = {k: statistics.median(x[k] for x in vals) for k in ("p50_ms", "p95_ms", "p99_ms")}
                lines.append(f"| {name} | {med['p50_ms']:.2f} ms | {med['p95_ms']:.2f} ms | {med['p99_ms']:.2f} ms |")
            lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    part = (argv or sys.argv[1:] or ["9_4_baseline"])[0]
    s = summarize(part)
    folder = REPORTS / part
    (folder / "summary.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
    (folder / "summary.md").write_text(render(s), encoding="utf-8")
    print(render(s))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
