"""Write the two lock files from the current virtual environment.

    python scripts/update_locks.py           # print what would change
    python scripts/update_locks.py --write   # write both files

* ``requirements-lock.txt``       RUNTIME lock: exactly the packages the application needs (the transitive closure of
                                  ``requirements.txt`` without the host-only tools). The Docker image installs this file.
* ``requirements-full-lock.txt``  everything installed in the host environment, including the host-only tools
                                  (Prefect, Evidently and their dependencies). Rebuild the host environment from this.

Why two: flows and drift reports run on the host (training needs the memory Docker would hold), so the tools
would only add size and attack surface to every container.

The closure follows each package's declared dependencies with their environment markers and extras, so it
does not depend on how pip happened to order its output.
"""

from __future__ import annotations

import argparse
import re
import sys
from importlib import metadata
from pathlib import Path

from packaging.markers import default_environment
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[1]
RUNTIME_LOCK = ROOT / "requirements-lock.txt"
FULL_LOCK = ROOT / "requirements-full-lock.txt"
# Direct dependencies of requirements.txt that are only needed on the host.
HOST_ONLY = {"prefect", "evidently", "wrapt"}


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def read_requirements(path: Path) -> list[Requirement]:
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            out.append(Requirement(line))
    return out


def installed() -> dict[str, metadata.Distribution]:
    dists: dict[str, metadata.Distribution] = {}
    for d in metadata.distributions():
        name = d.metadata["Name"]
        if name:
            dists.setdefault(norm(name), d)
    return dists


def closure(roots: list[Requirement], dists: dict[str, metadata.Distribution]) -> tuple[set[str], list[str]]:
    """Names of every installed distribution reachable from ``roots``; plus names that are required but absent."""
    env = default_environment()
    seen: dict[str, set[str]] = {}
    missing: list[str] = []
    stack: list[tuple[str, frozenset[str]]] = []

    def applies(req: Requirement, extras: frozenset[str]) -> bool:
        if req.marker is None:
            return True
        return any(req.marker.evaluate({**env, "extra": e}) for e in (extras | {""}))

    for r in roots:
        if applies(r, frozenset()):
            stack.append((norm(r.name), frozenset(r.extras)))
    while stack:
        name, extras = stack.pop()
        if name in seen and extras <= seen[name]:
            continue
        seen.setdefault(name, set()).update(extras)
        dist = dists.get(name)
        if dist is None:
            missing.append(name)
            continue
        for text in dist.requires or []:
            req = Requirement(text)
            if applies(req, frozenset(seen[name])):
                stack.append((norm(req.name), frozenset(req.extras)))
    return set(seen), sorted(set(missing))


def pins(names: set[str], dists: dict[str, metadata.Distribution]) -> list[str]:
    lines = [f"{dists[n].metadata['Name']}=={dists[n].version}" for n in names if n in dists]
    return sorted(lines, key=str.lower)


def compute() -> tuple[list[str], list[str], list[str]]:
    dists = installed()
    direct = [r for r in read_requirements(ROOT / "requirements.txt") if norm(r.name) not in HOST_ONLY]
    runtime_names, missing = closure(direct, dists)
    # the project itself and the build tools are not part of a lock
    skip = {"riskstream", "pip", "setuptools", "wheel"}
    runtime = pins(runtime_names - skip, dists)
    full = pins(set(dists) - skip, dists)
    return runtime, full, missing


def parse_lock(path: Path) -> dict[str, str]:
    out = {}
    raw = path.read_bytes()
    text = raw.decode("utf-16") if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else raw.decode("utf-8-sig")
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "==" in line:
            n, v = line.split("==", 1)
            out[norm(n)] = v
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--compare", help="compare the computed runtime lock with this file (e.g. one from git)")
    args = ap.parse_args()
    runtime, full, missing = compute()
    print(f"runtime lock: {len(runtime)} packages; full lock: {len(full)} packages; required but not installed: {missing or 'none'}")
    mine = {norm(p.split("==")[0]): p.split("==")[1] for p in runtime}

    ref_path = Path(args.compare) if args.compare else RUNTIME_LOCK
    if ref_path.exists():
        ref = parse_lock(ref_path)
        only_new = sorted(set(mine) - set(ref))
        only_old = sorted(set(ref) - set(mine))
        changed = sorted(n for n in set(mine) & set(ref) if mine[n] != ref[n])
        print(f"vs {ref_path.name}: added {only_new or 'none'}; removed {only_old or 'none'}")
        print("  version changes:", [f"{n} {ref[n]} -> {mine[n]}" for n in changed] or "none")
    if args.write:
        header = ("# Generated by scripts/update_locks.py. Do not edit by hand.\n")
        RUNTIME_LOCK.write_text(header + "# RUNTIME lock: what the Docker image installs.\n" + "\n".join(runtime) + "\n",
                                encoding="utf-8", newline="\n")
        FULL_LOCK.write_text(header + "# FULL lock: the host environment, including Prefect and Evidently.\n"
                             + "\n".join(full) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {RUNTIME_LOCK.name} and {FULL_LOCK.name}")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
