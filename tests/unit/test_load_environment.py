"""Phase 9.1 tooling: Docker output parsing, the start check and the stop rule (no psutil needed)."""

import pytest

from loadtest import environment as env
from loadtest.safety import SafetyGuard

CFG = env.load_config()


def test_config_holds_the_decided_levels_targets_and_fixed_correctness():
    assert CFG["levels"]["api_rps"] == {"smoke": 1, "baseline": 5, "light": 10, "moderate": 25, "heavy": 50, "stress": 100}
    assert CFG["levels"]["console_users"]["stress"] == 50 and CFG["levels"]["max_real_browsers"] == 3
    assert CFG["durations_s"]["final_soak"] == 3600
    assert CFG["slo"]["ieee_score_p95_ms"] == 250 and CFG["slo"]["paysim_score_p95_ms"] == 100
    assert CFG["slo"]["success_rate_min"] == 0.99 and CFG["slo"]["worker_recovery_s"] == 30
    assert set(CFG["correctness"].values()) == {0} and len(CFG["correctness"]) == 8


@pytest.mark.parametrize("text, mb", [("512MiB", 512), ("1.5GiB", 1536), ("0B", 0), ("768 MiB", 768)])
def test_parse_size(text, mb):
    assert env.parse_size(text) / env.MB == pytest.approx(mb)


def test_parse_docker_stats_reads_cpu_and_memory_and_skips_noise():
    lines = ['{"Name":"riskstream-redis-1","CPUPerc":"0.52%","MemUsage":"12.3MiB / 768MiB"}',
             "warning: something", "",
             '{"Name":"riskstream-postgres-1","CPUPerc":"1.00%","MemUsage":"80MiB / 768MiB"}']
    rows = env.parse_docker_stats(lines)
    assert [r["name"] for r in rows] == ["riskstream-postgres-1", "riskstream-redis-1"]
    assert rows[1] == {"name": "riskstream-redis-1", "cpu_percent": 0.52, "mem_used_mb": 12.3, "mem_limit_mb": 768.0}


def test_start_check_uses_config_or_override():
    assert env.verdict(450, CFG)["may_start"] is True
    assert env.verdict(399, CFG)["may_start"] is False
    assert env.verdict(450, CFG, required_mb=600) == {"available_mb": 450, "required_mb": 600, "may_start": False}


def test_guard_trips_only_after_consecutive_low_samples():
    g = SafetyGuard(250, 3, 512)
    assert g.check(240, 1000) is None and g.check(240, 1000) is None
    assert g.check(300, 1000) is None                  # recovery resets the streak
    assert g.check(200, 1000) is None and g.check(200, 1000) is None
    reason = g.check(200, 1000)
    assert reason and "below 250 MB for 3 consecutive" in reason
    assert g.check(900, 1000) == reason                # stays tripped


def test_guard_trips_on_pagefile_growth_from_the_run_start():
    g = SafetyGuard(250, 5, 512)
    assert g.check(800, 2000) is None                  # baseline swap 2,000 MB
    assert g.check(800, 2512) is None                  # exactly the limit is allowed
    assert "pagefile use grew 513 MB" in g.check(800, 2513)
    assert SafetyGuard.from_config(CFG).max_swap_growth_mb == 1536   # revised backstop (original 512)


def test_guard_ignores_the_observed_short_bursts():
    g = SafetyGuard.from_config(CFG)                   # sustained 1,000/s over 60 s; burst 5,000/s over 10 s
    trace = [0] * 30 + [2_748, 1_500, 1_200, 1_000, 900, 800, 700, 500, 400, 300] + [20] * 30   # the 1,074/10 s trip
    assert all(g.check(800, 2000, p) is None for p in trace)
    idle = [0] * 20 + [1_088, 4_501, 11_785, 10_660, 680] + [0] * 20                       # idle burst after Oracle stop
    g = SafetyGuard.from_config(CFG)
    assert all(g.check(800, 2000, p) is None for p in idle)          # 10 s mean 2,871 < 5,000


def test_guard_trips_on_sustained_paging_and_on_severe_bursts():
    g = SafetyGuard.from_config(CFG)
    reasons = [g.check(800, 2000, 1_200) for _ in range(60)]
    assert reasons[58] is None and "paging at 1200 pages/s averaged over 60 s" in reasons[59]
    g = SafetyGuard.from_config(CFG)
    reasons = [g.check(800, 2000, 6_000) for _ in range(10)]
    assert reasons[8] is None and "paging burst of 6000 pages/s" in reasons[9]
    assert SafetyGuard(250, 5, 512).check(800, 2000, 50_000) is None   # no page-in limits configured: ignored


def test_typeperf_lines():
    from loadtest.monitor import parse_typeperf_line

    assert parse_typeperf_line('"12/17/2026 23:18:11.366","32.432783"') == 32.432783
    assert parse_typeperf_line('"(PDH-CSV 4.0)","\\\\K\\Memory\\Pages Input/sec"') is None
    assert parse_typeperf_line("Exiting, please wait...") is None


def test_render_marks_a_blocked_start():
    snap = {"recorded_at": "t", "machine": {"os": "W", "python": "3.14", "cpu_logical": 8, "cpu_physical": 4,
                                            "cpu_percent_1s": 5.0, "ram_total_mb": 6020, "ram_available_mb": 300,
                                            "ram_used_percent": 95.0, "swap_total_mb": 9000, "swap_used_mb": 2000,
                                            "disk_free_gb": 40.0},
            "docker": {"available": False, "error": "daemon down"},
            "riskstream": {"migration": "0009 (head)", "paysim_artifacts_present": True, "ieee_artifacts_present": True,
                           "tools": {"locust": None}},
            "top_processes": [], "start_check": env.verdict(300, CFG)}
    md = env.render(snap)
    assert "**NO**" in md and "daemon down" in md and "locust None" in md
