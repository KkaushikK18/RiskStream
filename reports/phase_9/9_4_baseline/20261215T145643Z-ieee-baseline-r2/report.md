# Phase 9.4 run: ieee baseline-r2

Tag `964e9fff53`, started 2026-12-15T14:57:00.209455+00:00. Environment A (host processes), disposable database `riskstream_load_964e9fff53`. 662 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (16.9 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 16.5% of requests started while another was in flight; 4.2% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,490 | 1,490 |
| Successful | 1,490 (100.00%) | |
| Throughput | 4.99 req/s | |
| p50 | 34.00 ms | 30.19 ms |
| p95 | 86.00 ms | 80.60 ms |
| p99 | 150.00 ms | 157.86 ms |
| max | 290.08 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from per-payment trace durations (exact):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| features_prepared | 1,490 | 0.36 ms | 0.64 ms | 0.95 ms |
| policy_applied | 1,490 | 0.05 ms | 0.09 ms | 0.13 ms |
| prediction_generated | 1,490 | 2.77 ms | 5.07 ms | 6.50 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 292.00 / 110.80 / 297.40 MB |
| API private bytes start / end / peak | 697.70 / 710.90 / 711.30 MB |
| API CPU mean / peak | 8.00% / 24.90% |
| Host available RAM min / mean | 338 / 615 MB |
| Host CPU mean | 26.30% |
| Pagefile growth | -1 MB |

- riskstream-postgres-1: memory peak 163.0 of 768.0 MB, CPU peak 13.3%
- riskstream-redis-1: memory peak 9.0 of 768.0 MB, CPU peak 11.8%
- riskstream-redpanda-1: memory peak 207.9 of 768.0 MB, CPU peak 18.9%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,490 |
| Persisted decisions | 1,490 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,490 |
| Decisions | {'APPROVE': 1423, 'DECLINE': 36, 'REVIEW': 31} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 86.0 ms vs 250 ms, success 1.0 vs 0.99.
