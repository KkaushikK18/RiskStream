# Phase 9.4 run: paysim baseline-r3

Tag `accb40dec6`, started 2026-12-15T15:02:55.004567+00:00. Environment A (host processes), disposable database `riskstream_load_accb40dec6`. 820 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (33.8 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 15.9% of requests started while another was in flight; 4.0% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,506 | 1,506 |
| Successful | 1,506 (100.00%) | |
| Throughput | 5.04 req/s | |
| p50 | 39.00 ms | 40.72 ms |
| p95 | 65.00 ms | 65.83 ms |
| p99 | 160.00 ms | 177.71 ms |
| max | 1,242.68 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 1,506 | 6.15 ms | 11.32 ms | 46.02 ms |
| history_query | 1,506 | 11.51 ms | 16.61 ms | 51.57 ms |
| feature_derivation | 1,506 | 3.51 ms | 7.65 ms | 14.03 ms |
| model_inference | 1,506 | 1.66 ms | 3.72 ms | 6.46 ms |
| persist | 1,506 | 12.52 ms | 27.85 ms | 55.17 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 245.70 / 105.80 / 285.40 MB |
| API private bytes start / end / peak | 699.60 / 714.40 / 717.30 MB |
| API CPU mean / peak | 11.10% / 34.30% |
| Host available RAM min / mean | 304 / 1,104 MB |
| Host CPU mean | 22.00% |
| Pagefile growth | 234 MB |

- riskstream-postgres-1: memory peak 163.4 of 768.0 MB, CPU peak 12.5%
- riskstream-redis-1: memory peak 9.3 of 768.0 MB, CPU peak 8.1%
- riskstream-redpanda-1: memory peak 207.7 of 768.0 MB, CPU peak 17.1%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,506 |
| Persisted decisions | 1,506 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,506 |
| Decisions | {'DECLINE': 6, 'APPROVE': 1500} |
| PaySim feature source | {'postgres_fallback': 1506} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 65.0 ms vs 100 ms, success 1.0 vs 0.99.
