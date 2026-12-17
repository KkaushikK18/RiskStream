"""Phase 9.3 evidence collection: host and process sampling, container stats, server-side latency.

* `Sampler` (thread): every second records available RAM, pagefile use, host CPU and the RSS/CPU of named
  processes (the API, Locust); every `docker_every` samples it also records container CPU and memory. Each
  sample goes through the stop rule (loadtest.safety); when it trips, `on_trip` is called once.
* `histogram_quantiles`: p50/p95/p99 from the difference of two Prometheus histogram scrapes of the API, so the
  server-side latency of exactly this run is reported next to Locust's client-side latency.

The pure functions are unit-tested; the sampler needs psutil and a live machine.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from typing import Any

from loadtest.environment import MB, _run, parse_docker_stats
from loadtest.safety import SafetyGuard

# ----------------------------------------------------------------------------------------- Prometheus (pure)


def parse_histograms(text: str, metric: str, label: str = "route") -> dict[str, dict[float, float]]:
    """Cumulative bucket counts per label value: {route: {le: count}}, from Prometheus text format."""
    from prometheus_client.parser import text_string_to_metric_families

    out: dict[str, dict[float, float]] = {}
    for fam in text_string_to_metric_families(text):
        if fam.name != metric:
            continue
        for s in fam.samples:
            if s.name.endswith("_bucket"):
                key = s.labels.get(label, "")
                le = math.inf if s.labels["le"] in ("+Inf", "inf") else float(s.labels["le"])
                out.setdefault(key, {})[le] = out.get(key, {}).get(le, 0.0) + s.value
    return out


def parse_values(text: str, names: tuple[str, ...]) -> dict[str, float]:
    """Gauge or counter values summed over their labels, from Prometheus text format (missing = 0)."""
    from prometheus_client.parser import text_string_to_metric_families

    out = dict.fromkeys(names, 0.0)
    for fam in text_string_to_metric_families(text):
        for s in fam.samples:
            if s.name in out:
                out[s.name] += s.value
    return out


def bucket_delta(before: dict[float, float], after: dict[float, float]) -> dict[float, float]:
    return {le: after[le] - before.get(le, 0.0) for le in sorted(after)}


def histogram_quantiles(buckets: dict[float, float], qs=(0.5, 0.95, 0.99)) -> dict[str, float | None]:
    """Linear interpolation inside the bucket, as Prometheus' histogram_quantile does. Values in ms.

    Returns None for every quantile when there are no observations. A quantile that falls in the +Inf bucket
    returns the largest finite bound, marked by `upper_bound_only`.
    """
    les = sorted(buckets)
    total = buckets[les[-1]] if les else 0.0
    out: dict[str, Any] = {"count": int(total)}
    for q in qs:
        key = f"p{round(q * 100):d}_ms"
        if total <= 0:
            out[key] = None
            continue
        rank, prev_le, prev_c = q * total, 0.0, 0.0
        value = None
        for le in les:
            c = buckets[le]
            if c >= rank:
                if math.isinf(le):
                    value, out["upper_bound_only"] = prev_le, True
                else:
                    value = prev_le + (le - prev_le) * ((rank - prev_c) / (c - prev_c) if c > prev_c else 1.0)
                break
            prev_le, prev_c = le, c
        out[key] = None if value is None else round(value * 1000, 2)
    return out


def summarize_samples(samples: list[dict[str, Any]], process: str) -> dict[str, Any]:
    """Peak and mean of the named process and the host, plus RSS growth first-to-last minute."""
    mine = [s["processes"][process] for s in samples if process in s.get("processes", {})]
    avail = [s["available_mb"] for s in samples]
    out: dict[str, Any] = {"samples": len(samples)}
    if mine:
        k = max(1, min(60, len(mine) // 4))

        def first_last(key):
            vals = [m.get(key, m["rss_mb"]) for m in mine]
            return max(vals), round(sum(vals[:k]) / k, 1), round(sum(vals[-k:]) / k, 1)

        rss_peak, rss_start, rss_end = first_last("rss_mb")
        priv_peak, priv_start, priv_end = first_last("private_mb")
        cpu = [m["cpu_percent"] for m in mine]
        out[process] = {"rss_peak_mb": rss_peak, "rss_start_mb": rss_start, "rss_end_mb": rss_end,
                        "private_peak_mb": priv_peak, "private_start_mb": priv_start, "private_end_mb": priv_end,
                        "cpu_mean_percent": round(sum(cpu) / len(cpu), 1), "cpu_peak_percent": max(cpu)}
    if avail:
        out["host"] = {"available_min_mb": min(avail), "available_mean_mb": round(sum(avail) / len(avail)),
                       "cpu_mean_percent": round(sum(s["cpu_percent"] for s in samples) / len(samples), 1),
                       "swap_growth_mb": round(samples[-1]["swap_used_mb"] - samples[0]["swap_used_mb"])}
        pages = [s["page_in_per_s"] for s in samples if s.get("page_in_per_s") is not None]
        if pages:
            out["host"] |= {"page_in_mean_per_s": round(sum(pages) / len(pages), 1), "page_in_max_per_s": round(max(pages), 1),
                            "seconds_paging_over_100": sum(1 for p in pages if p > 100)}
    return out


# ----------------------------------------------------------------------------------------- paging (live)

PAGE_IN_COUNTER = r"\Memory\Pages Input/sec"


def parse_typeperf_line(line: str) -> float | None:
    """'"12/17/2026 23:18:11.366","32.43"' -> 32.43. Header and status lines -> None."""
    parts = [p.strip().strip('"') for p in line.strip().split(",")]
    if len(parts) < 2:
        return None
    try:
        return float(parts[1])
    except ValueError:
        return None


class PageInReader(threading.Thread):
    """Hard page-ins per second from Windows' `typeperf` (built in), one reading a second. None elsewhere."""

    def __init__(self) -> None:
        super().__init__(daemon=True, name="page-in-reader")
        self.latest: float | None = None
        self.proc = None

    def run(self) -> None:
        import subprocess
        import sys

        if sys.platform != "win32":
            return
        try:
            self.proc = subprocess.Popen(["typeperf", PAGE_IN_COUNTER, "-si", "1"], stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, text=True)
        except OSError:
            return
        for line in self.proc.stdout:
            value = parse_typeperf_line(line)
            if value is not None:
                self.latest = value

    def stop(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()


# ----------------------------------------------------------------------------------------- sampler (live)


class Sampler(threading.Thread):
    def __init__(self, guard: SafetyGuard, processes: dict[str, int], *, interval_s: float = 1.0,
                 docker_every: int = 5, on_trip: Callable[[str], None] | None = None) -> None:
        super().__init__(daemon=True, name="load-sampler")
        import psutil

        self.psutil, self.guard, self.interval_s, self.docker_every = psutil, guard, interval_s, docker_every
        self.on_trip = on_trip
        self.handles = {}
        self.samples: list[dict[str, Any]] = []
        self.containers: list[dict[str, Any]] = []
        self._stop = threading.Event()
        self.t0 = time.monotonic()      # sample "t" values are seconds since this instant
        self.paging = PageInReader()
        self.paging.start()
        for name, pid in processes.items():
            self.watch(name, pid)
        psutil.cpu_percent(None)

    def watch(self, name: str, pid: int) -> None:
        try:
            h = self.psutil.Process(pid)
            h.cpu_percent(None)
            self.handles[name] = h
        except self.psutil.Error:
            pass

    def _tree(self, h) -> tuple[float, float]:
        """RSS (MB) and CPU (% of one core) of a process and all its children.

        On Windows `venv\\Scripts\\python.exe` is a launcher whose child is the real interpreter, so the work is
        in the child. Child handles are cached because psutil's cpu_percent needs the previous call's state.
        """
        cache = self.__dict__.setdefault("_children", {})

        def mem(p):
            mi = p.memory_info()
            # Windows: rss is the working set, which the OS trims under memory pressure; `private` (private
            # bytes) is what the process has committed, so it is the measure used for leak analysis.
            return mi.rss, getattr(mi, "private", mi.rss)

        rss, private = mem(h)
        cpu = h.cpu_percent(None)
        for c in h.children(recursive=True):
            child = cache.get(c.pid)
            if child is None:
                child = cache[c.pid] = c
                child.cpu_percent(None)
                continue
            try:
                r, p = mem(child)
                rss, private, cpu = rss + r, private + p, cpu + child.cpu_percent(None)
            except self.psutil.Error:
                cache.pop(c.pid, None)
        return rss / MB, private / MB, cpu

    def stop(self) -> None:
        self._stop.set()
        self.join(timeout=15)
        self.paging.stop()

    def run(self) -> None:
        t0, n = self.t0, 0
        while not self._stop.is_set():
            vm, sw = self.psutil.virtual_memory(), self.psutil.swap_memory()
            procs = {}
            for name, h in list(self.handles.items()):
                try:
                    rss, private, cpu = self._tree(h)
                    procs[name] = {"rss_mb": round(rss, 1), "private_mb": round(private, 1), "cpu_percent": round(cpu, 1)}
                except self.psutil.Error:
                    procs[name] = {"rss_mb": 0.0, "private_mb": 0.0, "cpu_percent": 0.0, "gone": True}
            sample = {"t": round(time.monotonic() - t0, 1), "available_mb": round(vm.available / MB),
                      "swap_used_mb": round(sw.used / MB), "cpu_percent": self.psutil.cpu_percent(None),
                      "page_in_per_s": self.paging.latest, "processes": procs}
            self.samples.append(sample)
            reason = self.guard.check(sample["available_mb"], sample["swap_used_mb"], sample["page_in_per_s"])
            if reason and self.on_trip:
                cb, self.on_trip = self.on_trip, None
                cb(reason)
            if n % self.docker_every == 0:
                code, out = _run(["docker", "stats", "--no-stream", "--format", "{{json .}}"], timeout=20)
                if code == 0:
                    self.containers.append({"t": sample["t"], "stats": [c for c in parse_docker_stats(out.splitlines())
                                                                        if c["name"].startswith("riskstream-")]})
            n += 1
            self._stop.wait(max(0.0, self.interval_s - (time.monotonic() - t0 - sample["t"])))

    def window(self, start: float, end: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Samples and container snapshots whose `t` lies in [start, end) (seconds since t0)."""
        return ([s for s in self.samples if start <= s["t"] < end],
                [c for c in self.containers if start <= c["t"] < end])

    def container_peaks(self, snapshots: list[dict[str, Any]] | None = None) -> dict[str, dict[str, float]]:
        return container_summary(self.containers if snapshots is None else snapshots)


def container_summary(snapshots: list[dict[str, Any]]) -> dict[str, dict[str, float]]:
    """Peak memory and peak and mean CPU per container (CPU % is of one core, as docker stats reports it)."""
    peaks: dict[str, dict[str, float]] = {}
    sums: dict[str, list[float]] = {}
    for snap in snapshots:
        for c in snap["stats"]:
            p = peaks.setdefault(c["name"], {"mem_peak_mb": 0.0, "cpu_peak_percent": 0.0, "mem_limit_mb": c["mem_limit_mb"]})
            p["mem_peak_mb"] = max(p["mem_peak_mb"], c["mem_used_mb"])
            p["cpu_peak_percent"] = max(p["cpu_peak_percent"], c["cpu_percent"])
            sums.setdefault(c["name"], []).append(c["cpu_percent"])
    for name, v in sums.items():
        peaks[name]["cpu_mean_percent"] = round(sum(v) / len(v), 1)
    return peaks
