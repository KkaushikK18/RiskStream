"""Aggregate scheduled cohorts, including local misses and exact acknowledgement checks."""

from collections import Counter

from sqlalchemy import text

from loadtest.ladder import gauge_window, stability, window_stats
from loadtest.monitor import summarize_samples
from loadtest.run import exact_quantiles


def integrity(acked, pred, outbox):
    expected = set(acked)
    result = {"acknowledged": len(acked), "duplicate_acks": len(acked) - len(expected)}
    for key, ids in [("prediction", pred), ("outbox", outbox)]:
        seen = set(ids)
        result[key] = dict(
            rows=len(ids),
            missing=len(expected - seen),
            extra=len(seen - expected),
            duplicates=len(ids) - len(seen),
        )
    result["ok"] = (
        bool(expected)
        and len(expected) == len(acked)
        and all(
            r["rows"] == len(expected) and not r["missing"] for r in (result["prediction"], result["outbox"])
        )
    )
    return result


def reconciliation(rows, pred, outbox):
    status = {r[4]: r[3] for r in rows}
    result = integrity([r[4] for r in rows if r[3] == "201"], pred, outbox)
    for key, ids in [("prediction", pred), ("outbox", outbox)]:
        result[key]["unacknowledged_by_status"] = dict(
            Counter(status.get(tid, "unlogged") for tid in ids if status.get(tid) != "201")
        )
    result["prediction_outbox_mismatch"] = len(set(pred) ^ set(outbox))
    return result


def cohort(rows, start, end, rate, plan):
    part = [r for r in rows if start <= r[0] < end]
    stats = window_stats(
        [(due, ms, status == "201", status) for due, actual, ms, status, tid in part], start, end
    )
    stats["scheduled"] = (end - start) * rate
    stats["sent"] = sum(r[3] != "unsent" for r in part)
    stats["offered_observed_rps"] = round(stats["sent"] / (end - start), 2)
    stats["statuses"] = dict(Counter(r[3] for r in part))
    delays = [(r[1] - r[0]) * 1000 for r in part if r[3] != "unsent"]
    stats["rejection_ms"] = {
        code: exact_quantiles([r[2] for r in part if r[3] == code])
        for code in ("503", "429")
        if code in stats["statuses"]
    }
    stats["dispatch_p95_ms"] = exact_quantiles(delays)["p95_ms"] if delays else None
    stats["complete"] = len(part) == stats["scheduled"] and len({r[0] for r in part}) == len(part)
    if not stats["complete"]:
        stats["throughput_rps"] = stats["offered_observed_rps"] = None
    stats["checks"] = stability(stats, rate, plan["target"], plan["rules"])["checks"]
    stats["checks"]["p99"] = stats.get("p99_ms", float("inf")) <= plan["p99_target"]
    stats["pass"] = stats["complete"] and all(stats["checks"].values())
    return stats


def summarize(work, stack, plan, stop, sampler, watcher):
    path = work / "events.csv"
    rows = []
    if path.exists():
        for line in path.read_text().splitlines():
            if line.count(",") == 4:
                due, actual, ms, status, tid = line.split(",")
                rows.append((float(due), float(actual), float(ms), status, tid))
    engine = stack.engine()
    try:
        with engine.connect() as c:
            pred = c.scalars(text("SELECT transaction_id FROM predictions")).all()
            outbox = c.scalars(text("SELECT payload->>'transaction_id' FROM outbox_events")).all()
    finally:
        engine.dispose()
    check = reconciliation(rows, pred, outbox)
    offset = float((work / "origin").read_text()) - sampler.t0 if (work / "origin").exists() else 0
    phases = {}
    start = 0
    for name, rate, seconds in plan["steps"]:
        end = start + seconds
        stats = cohort(rows, start, end, rate, plan)
        stats["gauges"] = gauge_window(watcher.points, offset + start, offset + end)
        samples, _ = sampler.window(offset + start, offset + end)
        stats["resources"] = summarize_samples(samples, "api")
        stats["resources"]["locust"] = summarize_samples(samples, "locust").get("locust")
        stats["completions_in_window"] = sum(
            start <= r[1] + r[2] / 1000 < end and r[3] == "201" for r in rows
        )
        stats["minutes"] = [cohort(rows, i, i + 60, rate, plan) for i in range(start, end - 59, 60)]
        phases[name] = stats
        start = end
    complete = not stop and all(p["complete"] for p in phases.values())
    recovery = phases["recovery"]
    recovery_start = start - plan["steps"][-1][2]
    drain = max(
        [0]
        + [r[1] + r[2] / 1000 - recovery_start for r in rows if r[0] < recovery_start and r[3] != "unsent"]
    )
    return dict(
        tag=stack.tag,
        drain_s=round(drain, 3) if complete else None,
        plan=plan,
        stop=stop,
        complete=complete,
        integrity=check,
        phases=phases,
        recovery=complete and recovery["pass"] and all(m["pass"] for m in recovery["minutes"]),
    )
