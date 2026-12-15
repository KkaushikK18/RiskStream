# Phase 9.4 run: ieee baseline-r1

Tag `3161242c9f`, started 2026-12-15T14:35:32.667435+00:00. Environment A (host processes), disposable database `riskstream_load_3161242c9f`. 948 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (19.6 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s, poisson arrivals. 

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 533 | 533 |
| Successful | 533 (100.00%) | |
| Throughput | 5.18 req/s | |
| p50 | 38.00 ms | 35.81 ms |
| p95 | 270.00 ms | 283.75 ms |
| p99 | 1,300.00 ms | 2,417.50 ms |
| max | 3,123.61 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from per-payment trace durations (exact):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| features_prepared | 533 | 0.41 ms | 0.81 ms | 1.29 ms |
| policy_applied | 533 | 0.06 ms | 0.14 ms | 0.28 ms |
| prediction_generated | 533 | 3.32 ms | 10.66 ms | 29.42 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 278.90 / 95.30 / 296.70 MB |
| API private bytes start / end / peak | 673.40 / 710.00 / 710.10 MB |
| API CPU mean / peak | 8.50% / 26.60% |
| Host available RAM min / mean | 515 / 677 MB |
| Host CPU mean | 39.50% |
| Pagefile growth | 662 MB |

- riskstream-postgres-1: memory peak 159.5 of 768.0 MB, CPU peak 16.5%
- riskstream-redis-1: memory peak 9.9 of 768.0 MB, CPU peak 16.9%
- riskstream-redpanda-1: memory peak 203.7 of 768.0 MB, CPU peak 19.4%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 533 |
| Persisted decisions | 533 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 533 |
| Decisions | {'DECLINE': 10, 'REVIEW': 13, 'APPROVE': 510} |

Failures: none. API log errors: 0. Stopped by safety rule: resource exhaustion: pagefile use grew 577 MB during the run (limit 512 MB). Bodies exhausted: False.

Provisional target check (informative at this load): p95 270.0 ms vs 250 ms, success 1.0 vs 0.99.
