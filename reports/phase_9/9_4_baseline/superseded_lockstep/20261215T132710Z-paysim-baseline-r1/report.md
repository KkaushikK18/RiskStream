# Phase 9.4 run: paysim baseline-r1

Tag `d21c2e8e7b`, started 2026-12-15T13:27:47.880164+00:00. Environment A (host processes), disposable database `riskstream_load_d21c2e8e7b`. 962 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (37.2 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,495 | 1,495 |
| Successful | 1,495 (100.00%) | |
| Throughput | 5.02 req/s | |
| p50 | 82.00 ms | 79.39 ms |
| p95 | 120.00 ms | 130.96 ms |
| p99 | 180.00 ms | 202.62 ms |
| max | 353.23 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 273.20 / 230.30 / 287.20 MB |
| API private bytes start / end / peak | 704.20 / 719.20 / 720.40 MB |
| API CPU mean / peak | 11.40% / 30.30% |
| Host available RAM min / mean | 483 / 631 MB |
| Host CPU mean | 22.90% |
| Pagefile growth | 58 MB |

- riskstream-postgres-1: memory peak 163.0 of 768.0 MB, CPU peak 12.3%
- riskstream-redis-1: memory peak 9.3 of 768.0 MB, CPU peak 7.0%
- riskstream-redpanda-1: memory peak 214.4 of 768.0 MB, CPU peak 20.1%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,495 |
| Persisted decisions | 1,495 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,495 |
| Decisions | {'DECLINE': 6, 'APPROVE': 1489} |
| PaySim feature source | {'postgres_fallback': 1495} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 120.0 ms vs 100 ms, success 1.0 vs 0.99.
