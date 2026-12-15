# Phase 9.4 run: paysim diag-1user-5rps

Tag `ea5dd0b1a8`, started 2026-12-15T14:06:12.468929+00:00. Environment A (host processes), disposable database `riskstream_load_ea5dd0b1a8`. 963 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (41.8 s) that exited first.

Offered load: 1 user(s) x 5.0 req/s = 5.0 req/s for 120 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 592 | 592 |
| Successful | 592 (100.00%) | |
| Throughput | 4.99 req/s | |
| p50 | 37.00 ms | 33.79 ms |
| p95 | 77.00 ms | 74.61 ms |
| p99 | 200.00 ms | 201.00 ms |
| max | 325.16 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 592 | 6.19 ms | 14.03 ms | 54.76 ms |
| history_query | 592 | 11.22 ms | 23.16 ms | 50.95 ms |
| feature_derivation | 592 | 3.28 ms | 7.43 ms | 14.20 ms |
| model_inference | 592 | 1.63 ms | 3.56 ms | 3.95 ms |
| persist | 592 | 12.39 ms | 28.70 ms | 103.91 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 266.30 / 105.30 / 280.50 MB |
| API private bytes start / end / peak | 674.50 / 706.10 / 706.10 MB |
| API CPU mean / peak | 10.20% / 24.90% |
| Host available RAM min / mean | 535 / 662 MB |
| Host CPU mean | 28.80% |
| Pagefile growth | -94 MB |

- riskstream-postgres-1: memory peak 152.8 of 768.0 MB, CPU peak 15.4%
- riskstream-redis-1: memory peak 9.2 of 768.0 MB, CPU peak 22.0%
- riskstream-redpanda-1: memory peak 212.7 of 768.0 MB, CPU peak 22.2%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 592 |
| Persisted decisions | 592 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 592 |
| Decisions | {'DECLINE': 4, 'APPROVE': 588} |
| PaySim feature source | {'postgres_fallback': 592} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 77.0 ms vs 100 ms, success 1.0 vs 0.99.
