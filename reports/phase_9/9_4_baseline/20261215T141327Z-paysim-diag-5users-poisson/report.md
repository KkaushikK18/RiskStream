# Phase 9.4 run: paysim diag-5users-poisson

Tag `071b1109e0`, started 2026-12-15T14:14:04.775997+00:00. Environment A (host processes), disposable database `riskstream_load_071b1109e0`. 815 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (37.5 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 120 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 578 | 578 |
| Successful | 578 (100.00%) | |
| Throughput | 4.90 req/s | |
| p50 | 38.00 ms | 37.29 ms |
| p95 | 110.00 ms | 100.28 ms |
| p99 | 190.00 ms | 202.20 ms |
| max | 268.57 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 578 | 6.20 ms | 16.50 ms | 52.03 ms |
| history_query | 578 | 10.83 ms | 26.66 ms | 57.33 ms |
| feature_derivation | 578 | 3.36 ms | 7.70 ms | 14.17 ms |
| model_inference | 578 | 1.65 ms | 3.66 ms | 5.48 ms |
| persist | 578 | 12.73 ms | 29.77 ms | 90.85 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 272.20 / 102.50 / 285.80 MB |
| API private bytes start / end / peak | 681.70 / 710.50 / 717.50 MB |
| API CPU mean / peak | 9.70% / 25.70% |
| Host available RAM min / mean | 434 / 639 MB |
| Host CPU mean | 28.40% |
| Pagefile growth | -13 MB |

- riskstream-postgres-1: memory peak 163.1 of 768.0 MB, CPU peak 16.8%
- riskstream-redis-1: memory peak 12.6 of 768.0 MB, CPU peak 6.2%
- riskstream-redpanda-1: memory peak 203.5 of 768.0 MB, CPU peak 13.9%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 578 |
| Persisted decisions | 578 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 578 |
| Decisions | {'DECLINE': 4, 'APPROVE': 574} |
| PaySim feature source | {'postgres_fallback': 578} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 110.0 ms vs 100 ms, success 1.0 vs 0.99.
