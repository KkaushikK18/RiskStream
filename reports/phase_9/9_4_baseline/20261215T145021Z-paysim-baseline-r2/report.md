# Phase 9.4 run: paysim baseline-r2

Tag `879a2a6fdb`, started 2026-12-15T14:50:57.003104+00:00. Environment A (host processes), disposable database `riskstream_load_879a2a6fdb`. 795 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (35.2 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 17.2% of requests started while another was in flight; 4.4% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,469 | 1,469 |
| Successful | 1,469 (100.00%) | |
| Throughput | 4.92 req/s | |
| p50 | 38.00 ms | 36.18 ms |
| p95 | 99.00 ms | 97.22 ms |
| p99 | 190.00 ms | 201.29 ms |
| max | 320.46 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from stage histograms (bucket-interpolated):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| idempotency_check | 1,469 | 6.27 ms | 20.08 ms | 52.54 ms |
| history_query | 1,469 | 10.15 ms | 26.69 ms | 56.52 ms |
| feature_derivation | 1,469 | 3.34 ms | 7.74 ms | 14.38 ms |
| model_inference | 1,469 | 1.66 ms | 3.65 ms | 3.99 ms |
| persist | 1,469 | 12.57 ms | 29.54 ms | 81.59 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 280.30 / 107.50 / 287.90 MB |
| API private bytes start / end / peak | 698.90 / 715.20 / 717.70 MB |
| API CPU mean / peak | 10.60% / 31.30% |
| Host available RAM min / mean | 478 / 684 MB |
| Host CPU mean | 26.10% |
| Pagefile growth | -20 MB |

- riskstream-postgres-1: memory peak 163.3 of 768.0 MB, CPU peak 15.4%
- riskstream-redis-1: memory peak 9.0 of 768.0 MB, CPU peak 17.9%
- riskstream-redpanda-1: memory peak 213.2 of 768.0 MB, CPU peak 37.5%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,469 |
| Persisted decisions | 1,469 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,469 |
| Decisions | {'DECLINE': 6, 'APPROVE': 1463} |
| PaySim feature source | {'postgres_fallback': 1469} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 99.0 ms vs 100 ms, success 1.0 vs 0.99.
