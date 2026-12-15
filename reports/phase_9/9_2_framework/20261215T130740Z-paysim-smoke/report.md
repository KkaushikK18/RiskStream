# Phase 9.2 run: paysim smoke

Tag `1f07eff70c`, started 2026-12-15T13:07:40.721386+00:00. Environment A (host processes), disposable database `riskstream_load_1f07eff70c`. 570 MB RAM available at start of 6,020 MB; 8 logical CPUs.

Offered load: 1 user(s) x 1.0 req/s = 1.0 req/s for 60 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 59 | 59 |
| Successful | 59 (100.00%) | |
| Throughput | 1.02 req/s | |
| p50 | 39.00 ms | 39.40 ms |
| p95 | 82.00 ms | 81.56 ms |
| p99 | 110.00 ms | 96.31 ms |
| max | 113.40 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 277.10 / 167.70 / 279.70 MB |
| API CPU mean / peak | 0.00% / 0.00% |
| Host available RAM min / mean | 267 / 427 MB |
| Host CPU mean | 24.40% |
| Pagefile growth | -4 MB |

- riskstream-postgres-1: memory peak 147.5 of 768.0 MB, CPU peak 8.4%
- riskstream-redis-1: memory peak 9.0 of 768.0 MB, CPU peak 5.8%
- riskstream-redpanda-1: memory peak 202.3 of 768.0 MB, CPU peak 13.5%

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

Provisional target check (informative at this load): p95 82.0 ms vs 100 ms, success 1.0 vs 0.99.
