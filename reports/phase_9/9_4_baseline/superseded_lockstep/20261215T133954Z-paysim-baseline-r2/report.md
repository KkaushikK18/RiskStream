# Phase 9.4 run: paysim baseline-r2

Tag `1884f928da`, started 2026-12-15T13:40:29.671078+00:00. Environment A (host processes), disposable database `riskstream_load_1884f928da`. 786 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (35.0 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,495 | 1,495 |
| Successful | 1,495 (100.00%) | |
| Throughput | 5.01 req/s | |
| p50 | 83.00 ms | 82.02 ms |
| p95 | 170.00 ms | 160.78 ms |
| p99 | 280.00 ms | 337.50 ms |
| max | 299.87 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 1,495 | 11.15 ms | 27.59 ms | 64.55 ms |
| history_query | 1,495 | 24.81 ms | 57.46 ms | 115.08 ms |
| feature_derivation | 1,495 | 6.92 ms | 14.75 ms | 27.01 ms |
| model_inference | 1,495 | 6.37 ms | 14.63 ms | 25.51 ms |
| persist | 1,495 | 24.37 ms | 56.02 ms | 102.85 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 207.30 / 203.20 / 286.00 MB |
| API private bytes start / end / peak | 704.20 / 718.90 / 720.60 MB |
| API CPU mean / peak | 12.20% / 31.20% |
| Host available RAM min / mean | 318 / 555 MB |
| Host CPU mean | 28.30% |
| Pagefile growth | -138 MB |

- riskstream-postgres-1: memory peak 164.0 of 768.0 MB, CPU peak 39.1%
- riskstream-redis-1: memory peak 13.0 of 768.0 MB, CPU peak 7.6%
- riskstream-redpanda-1: memory peak 214.8 of 768.0 MB, CPU peak 26.9%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,495 |
| Persisted decisions | 1,495 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,495 |
| Decisions | {'DECLINE': 6, 'APPROVE': 1489} |
| PaySim feature source | {'postgres_fallback': 1495} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 170.0 ms vs 100 ms, success 1.0 vs 0.99.
