# Phase 9.4 run: paysim baseline-r1

Tag `df457bc3d7`, started 2026-12-15T14:17:35.945545+00:00. Environment A (host processes), disposable database `riskstream_load_df457bc3d7`. 803 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (44.4 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 16.9% of requests started while another was in flight; 4.5% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,365 | 1,365 |
| Successful | 1,365 (100.00%) | |
| Throughput | 4.57 req/s | |
| p50 | 38.00 ms | 39.20 ms |
| p95 | 110.00 ms | 106.99 ms |
| p99 | 230.00 ms | 229.22 ms |
| max | 345.18 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 1,365 | 6.29 ms | 23.01 ms | 70.18 ms |
| history_query | 1,365 | 11.47 ms | 28.07 ms | 66.75 ms |
| feature_derivation | 1,365 | 3.39 ms | 7.91 ms | 18.35 ms |
| model_inference | 1,365 | 1.67 ms | 3.72 ms | 5.67 ms |
| persist | 1,365 | 12.86 ms | 29.85 ms | 89.25 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 233.00 / 63.40 / 285.70 MB |
| API private bytes start / end / peak | 698.50 / 714.60 / 717.60 MB |
| API CPU mean / peak | 9.60% / 43.70% |
| Host available RAM min / mean | 404 / 534 MB |
| Host CPU mean | 29.30% |
| Pagefile growth | -34 MB |

- riskstream-postgres-1: memory peak 163.6 of 768.0 MB, CPU peak 19.5%
- riskstream-redis-1: memory peak 12.4 of 768.0 MB, CPU peak 9.3%
- riskstream-redpanda-1: memory peak 215.6 of 768.0 MB, CPU peak 17.6%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,365 |
| Persisted decisions | 1,365 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,365 |
| Decisions | {'DECLINE': 6, 'APPROVE': 1359} |
| PaySim feature source | {'postgres_fallback': 1365} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 110.0 ms vs 100 ms, success 1.0 vs 0.99.
