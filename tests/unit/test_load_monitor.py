"""Phase 9.2/9.3 pure helpers: histogram quantiles, Locust CSV parsing, correctness accounting, body ids."""

import math

import pytest

from loadtest import monitor, payloads, run, stack

METRICS = """# HELP riskstream_http_request_duration_seconds Server-side request duration
# TYPE riskstream_http_request_duration_seconds histogram
riskstream_http_request_duration_seconds_bucket{le="0.01",method="POST",route="/v1/score"} 10.0
riskstream_http_request_duration_seconds_bucket{le="0.05",method="POST",route="/v1/score"} 90.0
riskstream_http_request_duration_seconds_bucket{le="0.1",method="POST",route="/v1/score"} 100.0
riskstream_http_request_duration_seconds_bucket{le="+Inf",method="POST",route="/v1/score"} 100.0
riskstream_http_request_duration_seconds_count{method="POST",route="/v1/score"} 100.0
riskstream_http_request_duration_seconds_sum{method="POST",route="/v1/score"} 3.0
riskstream_http_request_duration_seconds_bucket{le="0.01",method="GET",route="/health/ready"} 4.0
riskstream_http_request_duration_seconds_bucket{le="0.05",method="GET",route="/health/ready"} 4.0
riskstream_http_request_duration_seconds_bucket{le="0.1",method="GET",route="/health/ready"} 4.0
riskstream_http_request_duration_seconds_bucket{le="+Inf",method="GET",route="/health/ready"} 4.0
"""


def test_parse_histograms_groups_cumulative_buckets_by_route():
    h = monitor.parse_histograms(METRICS, "riskstream_http_request_duration_seconds")
    assert h["/v1/score"] == {0.01: 10.0, 0.05: 90.0, 0.1: 100.0, math.inf: 100.0}
    assert h["/health/ready"][math.inf] == 4.0


def test_quantiles_interpolate_inside_buckets_like_prometheus():
    q = monitor.histogram_quantiles({0.01: 10.0, 0.05: 90.0, 0.1: 100.0, math.inf: 100.0})
    assert q["count"] == 100
    assert q["p50_ms"] == pytest.approx(30.0)           # rank 50: 10 + (50-10)/(90-10) x 40 ms
    assert q["p95_ms"] == pytest.approx(75.0)           # rank 95: 50 + (95-90)/(100-90) x 50 ms
    assert q["p99_ms"] == pytest.approx(95.0)


def test_quantiles_of_a_run_are_the_difference_of_two_scrapes():
    before = {0.01: 10.0, 0.05: 90.0, 0.1: 100.0, math.inf: 100.0}
    after = {0.01: 10.0, 0.05: 90.0, 0.1: 200.0, math.inf: 200.0}   # 100 new requests, all 50-100 ms
    q = monitor.histogram_quantiles(monitor.bucket_delta(before, after))
    assert q["count"] == 100 and 50 < q["p50_ms"] <= 100


def test_quantiles_without_observations_or_in_the_overflow_bucket():
    assert monitor.histogram_quantiles({0.1: 0.0, math.inf: 0.0}) == {"count": 0, "p50_ms": None, "p95_ms": None, "p99_ms": None}
    q = monitor.histogram_quantiles({0.1: 50.0, math.inf: 100.0})
    assert q["p95_ms"] == pytest.approx(100.0) and q["upper_bound_only"] is True


def test_summarize_samples_reports_peak_growth_and_host():
    samples = [{"t": i, "available_mb": 800 - i, "swap_used_mb": 1000 + i, "cpu_percent": 10.0,
                "processes": {"api": {"rss_mb": 400.0 + i, "cpu_percent": 20.0}}} for i in range(8)]
    s = monitor.summarize_samples(samples, "api")
    assert s["api"]["rss_peak_mb"] == 407.0 and s["api"]["rss_start_mb"] == 400.5 and s["api"]["rss_end_mb"] == 406.5
    assert s["api"]["private_peak_mb"] == 407.0     # falls back to RSS when private bytes are not sampled
    samples[-1]["processes"]["api"]["private_mb"] = 500.0
    assert monitor.summarize_samples(samples, "api")["api"]["private_peak_mb"] == 500.0
    assert s["host"] == {"available_min_mb": 793, "available_mean_mb": 796, "cpu_mean_percent": 10.0, "swap_growth_mb": 7}


def test_read_locust_stats_and_failures(tmp_path):
    p = tmp_path / "locust_stats.csv"
    p.write_text("Type,Name,Request Count,Failure Count,Median Response Time,Average Response Time,Min Response Time,"
                 "Max Response Time,Average Content Size,Requests/s,Failures/s,50%,66%,75%,80%,90%,95%,98%,99%,99.9%,"
                 "99.99%,100%\n"
                 "POST,/v1/score,60,1,31,33.4,20,120,700,0.99,0.01,31,34,36,38,44,52,70,88,120,120,120\n"
                 ",Aggregated,60,1,31,33.4,20,120,700,0.99,0.01,31,34,36,38,44,52,70,88,120,120,120\n", encoding="utf-8")
    s = run.read_locust_stats(p, "/v1/score")
    assert s["requests"] == 60 and s["successes"] == 59 and s["success_rate"] == pytest.approx(59 / 60, abs=1e-5)
    assert (s["p50_ms"], s["p95_ms"], s["p99_ms"]) == (31.0, 52.0, 88.0)
    assert run.read_locust_stats(p, "/missing") is None and run.read_locust_stats(tmp_path / "none.csv", "x") is None
    f = tmp_path / "locust_failures.csv"
    f.write_text("Method,Name,Error,Occurrences\nPOST,/v1/score,HTTP 503 overloaded,1\n", encoding="utf-8")
    assert run.read_failures(f) == [{"error": "HTTP 503 overloaded", "occurrences": 1}]


@pytest.mark.parametrize("acked, rows, distinct, lost, dup, ok", [
    (100, 100, 100, 0, 0, True),
    (100, 99, 99, 1, 0, False),       # a 201 the database does not hold: lost
    (98, 100, 100, 0, 0, True),       # committed but the client timed out: not lost, reported separately
    (100, 101, 100, 0, 1, False),     # impossible with the unique keys, but counted if it happened
])
def test_correctness_accounting(acked, rows, distinct, lost, dup, ok):
    c = run.correctness(acked, rows, distinct)
    assert (c["lost_acknowledged"], c["duplicate_persisted"], c["ok"]) == (lost, dup, ok)


def test_bodies_needed_never_reuses_and_covers_the_offered_load():
    assert run.bodies_needed(1, 1.0, 60) == 86
    assert run.bodies_needed(10, 5.0, 600) == 33020


def test_local_hash_matches_the_api_key_hash():
    from riskstream.api.security import hash_key

    assert stack.hash_key("abc") == hash_key("abc")


def test_stack_round_trips_through_its_handover_file(tmp_path):
    s = stack.Stack("abc123def0", "riskstream_load_abc123def0", "postgresql+psycopg://o@h/riskstream_load_abc123def0",
                    "postgresql+psycopg://a@h/riskstream_load_abc123def0", None,
                    {"scorer": "k1", "reader": "k2", "labeler": "k3"}, False)
    s.save(tmp_path / "stack.json")
    back = stack.Stack.load(tmp_path / "stack.json")
    assert (back.database, back.keys, back.ieee) == (s.database, s.keys, False)
    assert back.api_env()["DATABASE_URL"] == s.app_url and back.api_env()["IEEE_MODEL_BUNDLE_PATH"] == ""
    (tmp_path / "bad.json").write_text((tmp_path / "stack.json").read_text().replace("riskstream_load_abc123def0", "riskstream"))
    with pytest.raises(ValueError):
        stack.Stack.load(tmp_path / "bad.json")


def test_body_ids_and_database_names_are_bounded_and_safe():
    assert payloads.paysim_id("0123456789", "ps_6294094") == "lt0123456789_ps_6294094"
    assert payloads.ieee_scenario("0123456789") == "lt0123456789_ieee"
    with pytest.raises(ValueError):
        payloads.paysim_id("x" * 60, "ps_1")
    assert stack.database_name("abc123def0") == "riskstream_load_abc123def0"
    for bad in ("x", "ABC123", "abc123;drop"):
        with pytest.raises(ValueError):
            stack.database_name(bad)


def test_exact_quantiles_use_nearest_rank():
    q = run.exact_quantiles([float(i) for i in range(1, 101)])
    assert (q["count"], q["p50_ms"], q["p95_ms"], q["p99_ms"], q["max_ms"]) == (100, 50.0, 95.0, 99.0, 100.0)
    assert run.exact_quantiles([7.0])["p99_ms"] == 7.0


def test_stage_quantiles_skip_stages_without_new_observations():
    before = {"route": {}, "stages": {"persist": {0.01: 5.0, math.inf: 5.0}}}
    after = {"route": {}, "stages": {"persist": {0.01: 5.0, math.inf: 5.0},
                                     "history_query": {0.01: 10.0, math.inf: 10.0}}}
    assert list(run.stage_quantiles(before, after)) == ["history_query"]


def test_arrival_stats_detect_bursts_and_overlap():
    even = [(i * 0.2, 40.0, True) for i in range(50)]                    # 5 req/s, 40 ms each: no overlap
    e = run.arrival_stats(even, 5)
    assert e["overlapped_share"] == 0 and e["gaps_under_10ms_share"] == 0 and e["inflight_at_start"] == {"0": 50}
    burst = [(i + k * 0.001, 80.0, True) for i in range(10) for k in range(5)]   # 5 at once every second
    b = run.arrival_stats(sorted(burst), 5)
    assert b["gaps_under_10ms_share"] == pytest.approx(40 / 49, abs=1e-3)
    assert b["inflight_at_start"] == {"0": 10, "1": 10, "2": 10, "3": 10, "4": 10}
    assert run.arrival_stats([(0.0, 1.0, True)], 1) == {"requests": 1}


def test_request_log_round_trip(tmp_path):
    p = tmp_path / "requests.csv"
    p.write_text("2.5,40.0,1\n1.0,30.5,0\n", encoding="utf-8")
    assert run.read_request_log(p) == [(1.0, 30.5, False), (2.5, 40.0, True)]
    assert run.read_request_log(tmp_path / "missing.csv") == []


def test_per_minute_p95_skips_minutes_with_too_few_requests():
    from loadtest.summarize import per_minute_p95

    log = [(i * 0.5, float(i % 100), True) for i in range(240)]       # 120 per minute for two minutes
    log += [(120.0 + i, 1.0, True) for i in range(10)]                 # a third minute with only 10 requests
    assert len(per_minute_p95(log)) == 2 and per_minute_p95([]) == []
