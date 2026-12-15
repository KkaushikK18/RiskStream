"""Phase 9.1: record the machine, Docker and RiskStream state before any measured run.

    python -m loadtest.environment                # write reports/phase_9/9_1_environment/<stamp>.{json,md}
    python -m loadtest.environment --require-free 400

Every later Phase 9 report embeds one of these snapshots, so a number is always tied to the memory, CPU and
service configuration it was measured on. psutil is required (requirements-load.txt).
"""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports" / "phase_9"
MB = 1024 * 1024


def load_config() -> dict[str, Any]:
    return yaml.safe_load((ROOT / "configs" / "load.yaml").read_text(encoding="utf-8"))


# ----------------------------------------------------------------------------------------- parsing (pure)

_UNITS = {"b": 1, "kb": 1e3, "kib": 1024, "mb": 1e6, "mib": MB, "gb": 1e9, "gib": 1024 ** 3}


def parse_size(text: str) -> float:
    """'512MiB' or '1.2GB' -> bytes, as Docker prints them."""
    t = text.strip().lower().replace(" ", "")
    for unit in sorted(_UNITS, key=len, reverse=True):
        if t.endswith(unit):
            return float(t[: -len(unit)]) * _UNITS[unit]
    return float(t)


def parse_docker_stats(lines: list[str]) -> list[dict[str, Any]]:
    """Parse `docker stats --no-stream --format '{{json .}}'` output."""
    out = []
    for line in lines:
        line = line.strip()
        if not line.startswith("{"):
            continue
        row = json.loads(line)
        used, _, limit = row.get("MemUsage", "0B / 0B").partition("/")
        out.append({"name": row["Name"], "cpu_percent": float(row.get("CPUPerc", "0%").rstrip("%") or 0),
                    "mem_used_mb": round(parse_size(used) / MB, 1), "mem_limit_mb": round(parse_size(limit) / MB, 1)})
    return sorted(out, key=lambda r: r["name"])


def verdict(available_mb: float, cfg: dict[str, Any], required_mb: float | None = None) -> dict[str, Any]:
    need = cfg["safety"]["start_min_available_mb"] if required_mb is None else required_mb
    return {"available_mb": round(available_mb), "required_mb": need, "may_start": available_mb >= need}


# ----------------------------------------------------------------------------------------- collection

def _run(cmd: list[str], timeout: float = 20) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=ROOT)
        return p.returncode, p.stdout
    except (OSError, subprocess.TimeoutExpired) as exc:
        return -1, str(exc)


def machine() -> dict[str, Any]:
    import psutil

    vm, sw = psutil.virtual_memory(), psutil.swap_memory()
    disk = psutil.disk_usage(str(ROOT))
    return {
        "os": platform.platform(), "python": sys.version.split()[0],
        "cpu_logical": psutil.cpu_count(), "cpu_physical": psutil.cpu_count(logical=False),
        "cpu_percent_1s": psutil.cpu_percent(interval=1.0),
        "ram_total_mb": round(vm.total / MB), "ram_available_mb": round(vm.available / MB),
        "ram_used_percent": vm.percent,
        "swap_total_mb": round(sw.total / MB), "swap_used_mb": round(sw.used / MB),
        "disk_free_gb": round(disk.free / 1024 ** 3, 1),
    }


def top_processes(n: int = 8) -> list[dict[str, Any]]:
    import psutil

    rows = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        mem = p.info.get("memory_info")
        if mem is not None:
            rows.append({"pid": p.info["pid"], "name": p.info["name"], "rss_mb": round(mem.rss / MB)})
    return sorted(rows, key=lambda r: -r["rss_mb"])[:n]


def docker() -> dict[str, Any]:
    code, out = _run(["docker", "info", "--format", "{{json .}}"])
    if code != 0:
        return {"available": False, "error": out.strip()[:200]}
    info = json.loads(out)
    _, stats = _run(["docker", "stats", "--no-stream", "--format", "{{json .}}"], timeout=40)
    containers = parse_docker_stats(stats.splitlines())
    return {"available": True, "server_version": info.get("ServerVersion"), "vm_cpus": info.get("NCPU"),
            "vm_memory_mb": round(info.get("MemTotal", 0) / MB),
            "containers": containers,
            "riskstream_mem_used_mb": round(sum(c["mem_used_mb"] for c in containers
                                                if c["name"].startswith("riskstream-")), 1),
            "other_containers": [c["name"] for c in containers if not c["name"].startswith("riskstream-")]}


def riskstream() -> dict[str, Any]:
    """Artifacts and schema the workloads depend on. Read-only."""
    from riskstream.config import Settings

    s = Settings()
    out: dict[str, Any] = {"paysim_bundle": str(s.model_bundle_path), "paysim_policy": str(s.policy_path)}
    out["paysim_artifacts_present"] = bool(s.model_bundle_path and (ROOT / s.model_bundle_path).exists())
    code, alembic = _run([sys.executable, "-m", "alembic", "current"], timeout=60)
    out["migration"] = alembic.strip().splitlines()[-1] if code == 0 and alembic.strip() else "unknown"
    try:
        from scripts.audit_ieee_serving import POLICY, VERSION

        out["ieee_bundle"] = VERSION
        out["ieee_artifacts_present"] = (ROOT / "models" / "candidates" / VERSION).exists() and (ROOT / POLICY).exists()
    except Exception as exc:  # artifacts are optional for a PaySim-only run
        out["ieee_artifacts_present"] = False
        out["ieee_error"] = type(exc).__name__
    import importlib.metadata as md

    out["tools"] = {}
    for pkg in ("locust", "psutil", "playwright", "httpx", "fastapi", "uvicorn", "lightgbm", "polars"):
        try:
            out["tools"][pkg] = md.version(pkg)
        except md.PackageNotFoundError:
            out["tools"][pkg] = None
    return out


def snapshot(required_mb: float | None = None) -> dict[str, Any]:
    cfg = load_config()
    m = machine()
    return {"recorded_at": datetime.now(UTC).isoformat(), "machine": m, "top_processes": top_processes(),
            "docker": docker(), "riskstream": riskstream(),
            "start_check": verdict(m["ram_available_mb"], cfg, required_mb)}


def render(s: dict[str, Any]) -> str:
    m, d, r, v = s["machine"], s["docker"], s["riskstream"], s["start_check"]
    lines = [f"# Phase 9.1 environment snapshot, {s['recorded_at']}", "",
             "| Item | Value |", "|---|---|",
             f"| OS / Python | {m['os']} / {m['python']} |",
             f"| CPU | {m['cpu_logical']} logical, {m['cpu_physical']} physical, {m['cpu_percent_1s']}% busy (1 s) |",
             f"| RAM | {m['ram_total_mb']:,} MB total, **{m['ram_available_mb']:,} MB available** ({m['ram_used_percent']}% used) |",
             f"| Pagefile | {m['swap_used_mb']:,} of {m['swap_total_mb']:,} MB in use |",
             f"| Disk free | {m['disk_free_gb']} GB |",
             f"| Measured run may start | **{'yes' if v['may_start'] else 'NO'}** "
             f"({v['available_mb']} MB available, {v['required_mb']} MB required) |"]
    if d.get("available"):
        lines += [f"| Docker | {d['server_version']}, VM {d['vm_cpus']} CPUs, {d['vm_memory_mb']:,} MB |",
                  f"| RiskStream containers | {d['riskstream_mem_used_mb']:,} MB in use |",
                  "", "| Container | CPU % | Memory used / limit (MB) |", "|---|---:|---:|"]
        lines += [f"| {c['name']} | {c['cpu_percent']:.1f} | {c['mem_used_mb']:,} / {c['mem_limit_mb']:,} |"
                  for c in d["containers"]]
        if d["other_containers"]:
            lines += ["", f"Other projects' containers running (not touched): {', '.join(d['other_containers'])}."]
    else:
        lines += [f"| Docker | not available: {d.get('error', '')} |"]
    lines += ["", "| RiskStream | Value |", "|---|---|", f"| Migration | {r['migration']} |",
              f"| PaySim artifacts present | {r['paysim_artifacts_present']} |",
              f"| IEEE-CIS artifacts present | {r['ieee_artifacts_present']} |",
              f"| Tools | {', '.join(f'{k} {v}' for k, v in r['tools'].items())} |",
              "", "Largest processes on the host:", "",
              "| Process | RSS (MB) |", "|---|---:|"]
    lines += [f"| {p['name']} ({p['pid']}) | {p['rss_mb']:,} |" for p in s["top_processes"]]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--require-free", type=float, help="MB of available RAM required (default from configs/load.yaml)")
    ap.add_argument("--label", default="assessment")
    args = ap.parse_args(argv)
    s = snapshot(args.require_free)
    folder = REPORTS / "9_1_environment"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{args.label}"
    (folder / f"{stem}.json").write_text(json.dumps(s, indent=2), encoding="utf-8")
    (folder / f"{stem}.md").write_text(render(s), encoding="utf-8")
    print(render(s))
    print(f"Written: {folder / stem}.json")
    return 0 if s["start_check"]["may_start"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
