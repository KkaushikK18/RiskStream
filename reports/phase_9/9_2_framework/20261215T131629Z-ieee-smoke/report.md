# Phase 9.2 run: ieee smoke

Tag `369405ad74`, started 2026-12-15T13:16:47.675491+00:00. Environment A (host processes), disposable database `riskstream_load_369405ad74`. 806 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (18.5 s) that exited first.

Offered load: 1 user(s) x 1.0 req/s = 1.0 req/s for 60 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 59 | 59 |
| Successful | 59 (100.00%) | |
| Throughput | 1.02 req/s | |
| p50 | 34.00 ms | 30.06 ms |
| p95 | 68.00 ms | 51.25 ms |
| p99 | 118.00 ms | 135.25 ms |
| max | 118.04 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 272.50 / 287.40 / 295.00 MB |
| API CPU mean / peak | 1.50% / 4.60% |
| Host available RAM min / mean | 308 / 432 MB |
| Host CPU mean | 28.00% |
| Pagefile growth | -8 MB |

- riskstream-postgres-1: memory peak 144.7 of 768.0 MB, CPU peak 15.7%
- riskstream-redis-1: memory peak 8.8 of 768.0 MB, CPU peak 6.6%
- riskstream-redpanda-1: memory peak 202.2 of 768.0 MB, CPU peak 19.6%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 59 |
| Persisted decisions | 59 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 59 |
| Decisions | {'APPROVE': 54, 'DECLINE': 3, 'REVIEW': 2} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 68.0 ms vs 250 ms, success 1.0 vs 0.99.
