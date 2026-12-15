# Phase 9.4 run: paysim baseline-r3

Tag `520868daa7`, started 2026-12-15T13:52:38.039493+00:00. Environment A (host processes), disposable database `riskstream_load_520868daa7`. 708 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (37.9 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,495 | 1,495 |
| Successful | 1,495 (100.00%) | |
| Throughput | 5.01 req/s | |
| p50 | 83.00 ms | 82.91 ms |
| p95 | 180.00 ms | 174.71 ms |
| p99 | 270.00 ms | 244.24 ms |
| max | 341.63 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 1,495 | 11.13 ms | 28.84 ms | 82.75 ms |
| history_query | 1,495 | 24.79 ms | 57.17 ms | 115.81 ms |
| feature_derivation | 1,495 | 6.96 ms | 14.45 ms | 25.48 ms |
| model_inference | 1,495 | 6.37 ms | 14.19 ms | 18.20 ms |
| persist | 1,495 | 23.99 ms | 55.56 ms | 111.03 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 265.80 / 187.10 / 287.00 MB |
| API private bytes start / end / peak | 703.30 / 718.80 / 719.80 MB |
| API CPU mean / peak | 11.80% / 30.60% |
| Host available RAM min / mean | 456 / 566 MB |
| Host CPU mean | 27.80% |
| Pagefile growth | -11 MB |

- riskstream-postgres-1: memory peak 168.0 of 768.0 MB, CPU peak 23.7%
- riskstream-redis-1: memory peak 9.0 of 768.0 MB, CPU peak 27.2%
- riskstream-redpanda-1: memory peak 206.6 of 768.0 MB, CPU peak 35.4%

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

Provisional target check (informative at this load): p95 180.0 ms vs 100 ms, success 1.0 vs 0.99.
