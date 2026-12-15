# Phase 9.2 run: ieee smoke

Tag `6d94596bc0`, started 2026-12-15T13:10:24.713555+00:00. Environment A (host processes), disposable database `riskstream_load_6d94596bc0`. 586 MB RAM available at start of 6,020 MB; 8 logical CPUs.

Offered load: 1 user(s) x 1.0 req/s = 1.0 req/s for 60 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 59 | 59 |
| Successful | 59 (100.00%) | |
| Throughput | 1.02 req/s | |
| p50 | 35.00 ms | 30.79 ms |
| p95 | 100.00 ms | 63.12 ms |
| p99 | 100.00 ms | 120.50 ms |
| max | 103.73 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 272.80 / 287.20 / 295.30 MB |
| API CPU mean / peak | 1.70% / 6.20% |
| Host available RAM min / mean | 301 / 374 MB |
| Host CPU mean | 23.60% |
| Pagefile growth | -4 MB |

- riskstream-postgres-1: memory peak 145.0 of 768.0 MB, CPU peak 5.9%
- riskstream-redis-1: memory peak 8.9 of 768.0 MB, CPU peak 5.6%
- riskstream-redpanda-1: memory peak 202.4 of 768.0 MB, CPU peak 16.5%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 59 |
| Persisted decisions | 59 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 59 |
| Decisions | {'REVIEW': 2, 'DECLINE': 3, 'APPROVE': 54} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 100.0 ms vs 250 ms, success 1.0 vs 0.99.
