# Phase 9.4 run: ieee baseline-r1

Tag `3310f54327`, started 2026-12-15T14:45:01.343214+00:00. Environment A (host processes), disposable database `riskstream_load_3310f54327`. 943 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (18.7 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 16.1% of requests started while another was in flight; 4.4% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,470 | 1,470 |
| Successful | 1,470 (100.00%) | |
| Throughput | 4.93 req/s | |
| p50 | 34.00 ms | 30.23 ms |
| p95 | 92.00 ms | 82.08 ms |
| p99 | 170.00 ms | 173.89 ms |
| max | 266.28 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from per-payment trace durations (exact):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| features_prepared | 1,470 | 0.36 ms | 0.67 ms | 0.88 ms |
| policy_applied | 1,470 | 0.05 ms | 0.09 ms | 0.12 ms |
| prediction_generated | 1,470 | 2.81 ms | 5.33 ms | 7.14 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 291.50 / 107.30 / 296.60 MB |
| API private bytes start / end / peak | 697.20 / 709.80 / 710.70 MB |
| API CPU mean / peak | 7.50% / 22.30% |
| Host available RAM min / mean | 679 / 847 MB |
| Host CPU mean | 26.60% |
| Pagefile growth | -86 MB |

- riskstream-postgres-1: memory peak 160.1 of 768.0 MB, CPU peak 10.6%
- riskstream-redis-1: memory peak 9.1 of 768.0 MB, CPU peak 11.2%
- riskstream-redpanda-1: memory peak 213.5 of 768.0 MB, CPU peak 36.0%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,470 |
| Persisted decisions | 1,470 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,470 |
| Decisions | {'APPROVE': 1403, 'DECLINE': 36, 'REVIEW': 31} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 92.0 ms vs 250 ms, success 1.0 vs 0.99.
