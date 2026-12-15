# Phase 9.4 run: paysim baseline-r1

Tag `9a4a616588`, started 2026-12-15T14:29:52.479016+00:00. Environment A (host processes), disposable database `riskstream_load_9a4a616588`. 895 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (38.7 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 16.2% of requests started while another was in flight; 4.2% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,428 | 1,428 |
| Successful | 1,428 (100.00%) | |
| Throughput | 4.78 req/s | |
| p50 | 38.00 ms | 38.61 ms |
| p95 | 87.00 ms | 87.08 ms |
| p99 | 210.00 ms | 215.63 ms |
| max | 583.03 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 1,428 | 6.22 ms | 16.93 ms | 57.27 ms |
| history_query | 1,428 | 11.27 ms | 24.76 ms | 74.22 ms |
| feature_derivation | 1,428 | 3.35 ms | 7.88 ms | 14.82 ms |
| model_inference | 1,428 | 1.66 ms | 3.71 ms | 6.14 ms |
| persist | 1,428 | 12.79 ms | 29.34 ms | 71.79 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 247.40 / 75.20 / 286.50 MB |
| API private bytes start / end / peak | 699.30 / 717.10 / 722.00 MB |
| API CPU mean / peak | 10.00% / 36.70% |
| Host available RAM min / mean | 392 / 560 MB |
| Host CPU mean | 27.80% |
| Pagefile growth | 203 MB |

- riskstream-postgres-1: memory peak 167.0 of 768.0 MB, CPU peak 18.1%
- riskstream-redis-1: memory peak 9.2 of 768.0 MB, CPU peak 11.3%
- riskstream-redpanda-1: memory peak 204.1 of 768.0 MB, CPU peak 48.9%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,428 |
| Persisted decisions | 1,428 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,428 |
| Decisions | {'DECLINE': 6, 'APPROVE': 1422} |
| PaySim feature source | {'postgres_fallback': 1428} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 87.0 ms vs 100 ms, success 1.0 vs 0.99.
