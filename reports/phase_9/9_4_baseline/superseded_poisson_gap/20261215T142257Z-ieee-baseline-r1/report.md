# Phase 9.4 run: ieee baseline-r1

Tag `971a3a7587`, started 2026-12-15T14:23:16.912393+00:00. Environment A (host processes), disposable database `riskstream_load_971a3a7587`. 835 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (19.2 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. Measured: 14.1% of requests started while another was in flight; 3.9% of gaps were under 10 ms.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,413 | 1,413 |
| Successful | 1,413 (100.00%) | |
| Throughput | 4.74 req/s | |
| p50 | 34.00 ms | 30.28 ms |
| p95 | 88.00 ms | 80.88 ms |
| p99 | 190.00 ms | 195.29 ms |
| max | 281.74 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from per-payment trace durations (exact):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| features_prepared | 1,413 | 0.36 ms | 0.65 ms | 0.86 ms |
| policy_applied | 1,413 | 0.05 ms | 0.09 ms | 0.14 ms |
| prediction_generated | 1,413 | 2.79 ms | 5.14 ms | 6.70 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 292.00 / 105.60 / 297.30 MB |
| API private bytes start / end / peak | 698.10 / 711.50 / 712.40 MB |
| API CPU mean / peak | 7.20% / 19.10% |
| Host available RAM min / mean | 376 / 564 MB |
| Host CPU mean | 26.40% |
| Pagefile growth | -4 MB |

- riskstream-postgres-1: memory peak 160.1 of 768.0 MB, CPU peak 18.6%
- riskstream-redis-1: memory peak 9.0 of 768.0 MB, CPU peak 17.2%
- riskstream-redpanda-1: memory peak 206.9 of 768.0 MB, CPU peak 28.6%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,413 |
| Persisted decisions | 1,413 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,413 |
| Decisions | {'APPROVE': 1349, 'DECLINE': 35, 'REVIEW': 29} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 88.0 ms vs 250 ms, success 1.0 vs 0.99.
