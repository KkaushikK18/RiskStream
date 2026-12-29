"""Build the Phase 9.6 evidence table from aggregate stream reports."""
import json

from loadtest.stack import PROJECT_ROOT

ROOT = PROJECT_ROOT / "reports/phase_9/9_6_streaming"


def report(paths):
    rows = [
        "# Phase 9.6 | Broker pipeline experiments",
        "",
        "Each experiment starts one worker, one relay and one sink. The rate includes time",
        "to drain after scheduled input. Lag is the peak sampled sum across partitions.",
        "A complete result means delivery checks passed within the drain allowance.",
        "Use in-window completions and lag trends to assess whether the worker kept up.",
        "",
        "| Evidence | Offered/s | Send seconds | Worker hold (s) | Delivered in window | Final deliveries | "
        "Effective/s | End-to-end p50 / p95 / p99 (ms) | Peak scoring / sink lag | Peak pending | Tail (s) | Status |",
        "|---|---:|---:|---:|---:|---:|---:|---|---|---:|---:|---|",
    ]
    for path in sorted(paths):
        d = json.loads(path.read_text(encoding="utf8"))
        label = "IEEE-CIS" if d["dataset"] == "ieee" else "PaySim"
        link = f"[{label} {d['tag']}]({path.parent.name}/stream.json)"
        if not d["complete"]:
            reason = d.get("stop") or d.get("error") or "delivery checks incomplete"
            rows.append(f"| {link} | {d['rate']} | {d['seconds']} | {d.get('hold', 0)} | — | — | — | — | — | — | — | {reason} |")
            continue
        n = d["rate"] * d["seconds"]
        final = d["samples"][-1]
        if (not all(c["ok"] and c["count"] == n for c in d["checks"].values())
                or any(final["score"] + final["sink"]) or final["pending"]):
            raise ValueError(f"Invalid completion flag in {path}")
        p = d["latency_ms"]["end_to_end"]
        peak = d["peak"]
        rows.append(f"| {link} | {d['rate']} | {d['seconds']} | {d.get('hold', 0)} | "
                    f"{d.get('completed_in_window', '—')} | {n} | {d['throughput']} | "
                    f"{p['p50']} / {p['p95']} / {p['p99']} | {peak['score']} / {peak['sink']} | "
                    f"{peak['pending']} | {d['drain_s']} | Complete |")
    return "\n".join(rows) + "\n"


if __name__ == "__main__":
    (ROOT / "summary.md").write_text(report(ROOT.glob("*/stream.json")), encoding="utf8")
