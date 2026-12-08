"""The runtime lock (what the Docker image installs) and the full lock (the host environment).

The image installs requirements-lock.txt, so host-only tools (Prefect, Evidently) must never leak into it, and every
runtime package must be pinned to the same version in both files.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
from packaging.requirements import Requirement

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("update_locks", ROOT / "scripts" / "update_locks.py")
ul = importlib.util.module_from_spec(spec)
sys.modules["update_locks"] = ul
spec.loader.exec_module(ul)


def pins(path: Path) -> dict[str, str]:
    return ul.parse_lock(path)


RUNTIME = pins(ROOT / "requirements-lock.txt")
FULL = pins(ROOT / "requirements-full-lock.txt")
HOST_ONLY_TOOLS = {"prefect", "evidently"}


def test_host_only_tools_are_in_the_full_lock_but_not_in_the_image_lock():
    assert HOST_ONLY_TOOLS <= set(FULL)
    assert not (HOST_ONLY_TOOLS & set(RUNTIME)), "the Docker image must not install Prefect or Evidently"
    assert "wrapt" not in RUNTIME                                   # only reachable through the host-only tools


def test_runtime_lock_is_a_subset_of_the_full_lock_with_identical_versions():
    assert set(RUNTIME) <= set(FULL)
    assert {n: (RUNTIME[n], FULL[n]) for n in RUNTIME if RUNTIME[n] != FULL[n]} == {}
    assert len(FULL) - len(RUNTIME) > 50                            # Prefect and Evidently bring many packages


def test_every_direct_requirement_is_locked_exactly():
    lines = [ln.split("#", 1)[0].strip() for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()]
    direct = [Requirement(ln) for ln in lines if ln]
    for r in direct:
        n = ul.norm(r.name)
        lock = FULL if n in ul.HOST_ONLY else RUNTIME
        assert n in lock, f"{r.name} is not locked"
        assert r.specifier.contains(lock[n], prereleases=False), f"{r.name}=={lock[n]} violates {r.specifier}"


def test_locks_are_exact_pins_without_development_builds():
    for name, path in (("runtime", "requirements-lock.txt"), ("full", "requirements-full-lock.txt")):
        for line in (ROOT / path).read_text(encoding="utf-8").splitlines():
            if line.strip() and not line.startswith("#"):
                pkg, _, version = line.partition("==")
                assert version and not any(c in version for c in "<>~!*, "), f"{name}: {line!r} is not an exact pin"
                assert ".dev" not in version, f"{name}: {line!r} is a development build"


def test_lock_files_are_plain_utf8_without_bom_for_the_dockerfile():
    for path in ("requirements-lock.txt", "requirements-full-lock.txt"):
        raw = (ROOT / path).read_bytes()
        assert not raw.startswith((b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff")), f"{path} has a BOM / UTF-16"
        assert b"\r\n" not in raw, f"{path} has CRLF line endings"
        raw.decode("utf-8")


def test_runtime_lock_keeps_the_pins_the_dockerfile_rewrites():
    # The Dockerfile drops pywin32 and swaps xgboost for xgboost-cpu by matching these exact names.
    assert "xgboost" in RUNTIME and "pywin32" in RUNTIME
    assert RUNTIME["redis"] == FULL["redis"]


# ------------------------------------------------------------------ the closure logic

class Fake:
    def __init__(self, name, requires=()):
        self.metadata = {"Name": name}
        self.version = "1.0"
        self.requires = list(requires)


def graph(*dists):
    return {ul.norm(d.metadata["Name"]): d for d in dists}


def test_closure_follows_dependencies_and_skips_unrelated_packages():
    g = graph(Fake("A", ["b>=1"]), Fake("B", ["E"]), Fake("E"), Fake("Unrelated"))
    names, missing = ul.closure([Requirement("a")], g)
    assert names == {"a", "b", "e"} and missing == []


def test_closure_honours_markers_and_extras():
    g = graph(Fake("A", ["b", 'c; extra == "x"', 'd; sys_platform == "no-such-platform"', 'win; sys_platform == "win32"']),
              Fake("B"), Fake("C"), Fake("D"), Fake("Win"))
    plain, _ = ul.closure([Requirement("a")], g)
    assert "c" not in plain and "d" not in plain                     # extra not requested; marker false
    with_extra, _ = ul.closure([Requirement("a[x]")], g)
    assert "c" in with_extra and "d" not in with_extra
    assert ("win" in plain) == (sys.platform == "win32")


def test_closure_reports_required_but_missing_packages_and_survives_cycles():
    g = graph(Fake("A", ["b", "ghost"]), Fake("B", ["a"]))           # a <-> b cycle, ghost is not installed
    names, missing = ul.closure([Requirement("a")], g)
    assert {"a", "b"} <= names and missing == ["ghost"]


def test_names_are_normalized():
    assert ul.norm("Typing_Extensions") == ul.norm("typing-extensions") == "typing-extensions"
    assert ul.norm("zope.interface") == "zope-interface"


@pytest.mark.parametrize("host_only", sorted(ul.HOST_ONLY))
def test_host_only_set_matches_requirements_file(host_only):
    names = {ul.norm(Requirement(ln.split("#", 1)[0].strip()).name)
             for ln in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines() if ln.split("#", 1)[0].strip()}
    assert host_only in names
