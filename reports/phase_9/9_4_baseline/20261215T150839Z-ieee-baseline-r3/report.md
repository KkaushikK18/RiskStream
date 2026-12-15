# Phase 9.4 run: ieee baseline-r3

Tag `7d39bc34cf`, started 2026-12-15T15:08:58.647052+00:00. Environment A (host processes), disposable database `riskstream_load_7d39bc34cf`. 998 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (19.1 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 14.7% of requests started while another was in flight; 3.5% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,525 | 1,525 |
| Successful | 1,525 (100.00%) | |
| Throughput | 5.11 req/s | |
| p50 | 35.00 ms | 29.92 ms |
| p95 | 48.00 ms | 48.73 ms |
| p99 | 67.00 ms | 71.63 ms |
| max | 129.95 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from per-payment trace durations (exact):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| features_prepared | 1,525 | 0.37 ms | 0.61 ms | 0.82 ms |
| policy_applied | 1,525 | 0.06 ms | 0.09 ms | 0.16 ms |
| prediction_generated | 1,525 | 3.04 ms | 4.88 ms | 6.30 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 290.70 / 108.00 / 296.10 MB |
| API private bytes start / end / peak | 697.50 / 710.80 / 711.50 MB |
| API CPU mean / peak | 7.90% / 20.30% |
| Host available RAM min / mean | 780 / 992 MB |
| Host CPU mean | 18.90% |
| Pagefile growth | -9 MB |

- riskstream-postgres-1: memory peak 160.1 of 768.0 MB, CPU peak 9.7%
- riskstream-redis-1: memory peak 13.9 of 768.0 MB, CPU peak 6.0%
- riskstream-redpanda-1: memory peak 216.3 of 768.0 MB, CPU peak 17.7%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,525 |
| Persisted decisions | 1,525 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,525 |
| Decisions | {'APPROVE': 1458, 'DECLINE': 36, 'REVIEW': 31} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 48.0 ms vs 250 ms, success 1.0 vs 0.99.
