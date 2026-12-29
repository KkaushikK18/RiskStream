"""Phase 9.5 ladder rules: level schedule, measured windows, stability, gauges, unique ids."""

import math

import pytest

from loadtest import environment, ladder
from loadtest.ids import unique_id

CFG = environment.load_config()
RULES = CFG["ladder"]["stable"]


def test_config_ladder_matches_the_decisions():
    lc = CFG["ladder"]
    assert lc["levels_rps"] == [10, 25, 50, 100] and lc["warm_up_s"] == 120 and lc["measure_s"] == 600
    assert lc["per_user_rps"] == 0.5 and RULES["min_success_rate"] == 0.99


def test_next_level_walks_the_list_then_extends_until_the_cap():
    listed = [10, 25, 50, 100]
    assert ladder.next_level([], listed, 1.5, 400) == 10
    assert ladder.next_level([10, 25], listed, 1.5, 400) == 50
    assert ladder.next_level(listed, listed, 1.5, 400) == 150
    assert ladder.next_level([*listed, 150, 225], listed, 1.5, 400) == 340   # 337.5 rounded to 5
    assert ladder.next_level([*listed, 150, 225, 340], listed, 1.5, 400) is None
    assert ladder.next_level(listed, listed, 1.5, 0) is None                 # trial: no extension


def test_users_keep_the_per_user_rate():
    assert ladder.users_for(10, 0.5) == 20 and ladder.users_for(25, 0.5) == 50 and ladder.users_for(0.2, 0.5) == 1


def test_window_stats_count_only_requests_started_inside():
    log = [(0.5, 10.0, True, ""), (1.0, 20.0, True, ""), (5.0, 30.0, False, "HTTP 503 overloaded"),
           (9.9, 40.0, True, ""), (10.0, 99.0, True, "")]
    s = ladder.window_stats(log, 1.0, 10.0)
    assert (s["requests"], s["successes"]) == (3, 2) and s["errors"] == {"HTTP 503 overloaded": 1}
    assert s["throughput_rps"] == pytest.approx(2 / 9, abs=0.01) and s["p50_ms"] == 20.0 and s["max_ms"] == 40.0
    assert ladder.window_stats([], 0, 10)["success_rate"] is None


def test_stability_requires_all_three_checks():
    good = {"success_rate": 1.0, "throughput_rps": 49.0, "p95_ms": 80.0}
    assert ladder.stability(good, 50, 100, RULES)["stable"] is True
    assert ladder.stability(good | {"throughput_rps": 47.4}, 50, 100, RULES)["checks"]["throughput"] is False
    assert ladder.stability(good | {"success_rate": 0.989}, 50, 100, RULES)["stable"] is False
    assert ladder.stability(good | {"p95_ms": 101.0}, 50, 100, RULES)["checks"] == {
        "success_rate": True, "throughput": True, "p95": False}
    assert ladder.stability({"success_rate": None, "throughput_rps": None}, 50, 100, RULES)["stable"] is False


def test_gauge_window_takes_max_and_counter_increase():
    pts = [(t, {"riskstream_http_inflight_requests": float(t % 7), "riskstream_db_pool_checked_out": 3.0,
                "riskstream_load_shed_total": float(t), "riskstream_rate_limited_total": 0.0,
                "riskstream_dependency_errors_total": 0.0}) for t in range(0, 30, 5)]
    g = ladder.gauge_window(pts, 5, 20)
    assert g["inflight_max"] == 6.0 and g["db_pool_checked_out_max"] == 3.0
    assert g["load_shed_increase"] == 15.0 and g["rate_limited_increase"] == 0.0
    assert ladder.gauge_window(pts, 100, 200) == {}


def test_unique_ids_stay_valid_identifiers():
    import re

    pattern = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")      # api/schemas/common.py IDENTIFIER
    for original in ("lt0123456789_ps_6294094", "ieee_3405305"):
        uid = unique_id(original, "L12", 3)
        assert pattern.match(uid) and uid.startswith(original) and uid.endswith("_L12p3")
    assert unique_id("x", "L1", 0) != unique_id("x", "L1", 1) != unique_id("x", "L2", 1)


def test_first_minute_uses_the_measured_window_start():
    log = [(float(s), float(s), True, "") for s in range(0, 120)]
    q = ladder.first_minute(log, 30.0)
    assert q["count"] == 60 and q["p50_ms"] == 59.0 and not math.isnan(q["max_ms"])


def test_partial_window_cannot_establish_capacity():
    levels = [{"offered_rps": 10, "partial": False, "stability": {"stable": True}},
              {"offered_rps": 25, "partial": True, "stability": {"stable": True}},
              {"offered_rps": 50, "partial": True, "stability": {"stable": False}}]
    assert ladder.capacity(levels) == (10, None)
    levels[2]["partial"] = False
    assert ladder.capacity(levels) == (10, 50)
