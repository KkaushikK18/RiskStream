# Phase 9.4 run: paysim diag-5users-constant

Tag `f6d2637e09`, started 2026-12-15T14:11:03.373141+00:00. Environment A (host processes), disposable database `riskstream_load_f6d2637e09`. 700 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (44.9 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 120 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 595 | 595 |
| Successful | 595 (100.00%) | |
| Throughput | 5.04 req/s | |
| p50 | 94.00 ms | 93.14 ms |
| p95 | 240.00 ms | 225.69 ms |
| p99 | 340.00 ms | 485.16 ms |
| max | 585.95 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 595 | 12.23 ms | 48.21 ms | 103.55 ms |
| history_query | 595 | 28.68 ms | 82.12 ms | 131.25 ms |
| feature_derivation | 595 | 7.82 ms | 14.85 ms | 30.30 ms |
| model_inference | 595 | 7.18 ms | 14.71 ms | 26.09 ms |
| persist | 595 | 25.60 ms | 60.65 ms | 122.53 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 257.80 / 255.10 / 283.90 MB |
| API private bytes start / end / peak | 683.40 / 717.10 / 719.00 MB |
| API CPU mean / peak | 13.40% / 41.90% |
| Host available RAM min / mean | 471 / 561 MB |
| Host CPU mean | 44.70% |
| Pagefile growth | -70 MB |

- riskstream-postgres-1: memory peak 163.3 of 768.0 MB, CPU peak 15.6%
- riskstream-redis-1: memory peak 11.7 of 768.0 MB, CPU peak 8.8%
- riskstream-redpanda-1: memory peak 215.2 of 768.0 MB, CPU peak 34.5%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 595 |
| Persisted decisions | 595 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 595 |
| Decisions | {'DECLINE': 4, 'APPROVE': 591} |
| PaySim feature source | {'postgres_fallback': 595} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 240.0 ms vs 100 ms, success 1.0 vs 0.99.
