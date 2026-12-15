# Phase 9.2 run: paysim smoke

Tag `0ce3a7aefa`, started 2026-12-15T13:14:38.453608+00:00. Environment A (host processes), disposable database `riskstream_load_0ce3a7aefa`. 850 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (34.7 s) that exited first.

Offered load: 1 user(s) x 1.0 req/s = 1.0 req/s for 60 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 59 | 59 |
| Successful | 59 (100.00%) | |
| Throughput | 1.02 req/s | |
| p50 | 38.00 ms | 39.92 ms |
| p95 | 98.00 ms | 76.25 ms |
| p99 | 169.00 ms | 191.00 ms |
| max | 169.15 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 257.20 / 149.00 / 279.80 MB |
| API CPU mean / peak | 2.40% / 7.70% |
| Host available RAM min / mean | 391 / 584 MB |
| Host CPU mean | 26.30% |
| Pagefile growth | -6 MB |

- riskstream-postgres-1: memory peak 147.2 of 768.0 MB, CPU peak 14.6%
- riskstream-redis-1: memory peak 9.0 of 768.0 MB, CPU peak 13.3%
- riskstream-redpanda-1: memory peak 202.4 of 768.0 MB, CPU peak 15.9%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 59 |
| Persisted decisions | 59 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 59 |
| Decisions | {'APPROVE': 59} |
| PaySim feature source | {'postgres_fallback': 59} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 98.0 ms vs 100 ms, success 1.0 vs 0.99.
