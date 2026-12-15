# Phase 9.4 run: ieee baseline-r1

Tag `2692267c54`, started 2026-12-15T13:33:25.114534+00:00. Environment A (host processes), disposable database `riskstream_load_2692267c54`. 879 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (18.1 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,495 | 1,495 |
| Successful | 1,495 (100.00%) | |
| Throughput | 5.02 req/s | |
| p50 | 70.00 ms | 65.90 ms |
| p95 | 130.00 ms | 114.42 ms |
| p99 | 250.00 ms | 239.03 ms |
| max | 356.28 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 237.40 / 195.60 / 297.60 MB |
| API private bytes start / end / peak | 698.80 / 710.70 / 710.90 MB |
| API CPU mean / peak | 9.40% / 25.00% |
| Host available RAM min / mean | 525 / 672 MB |
| Host CPU mean | 28.40% |
| Pagefile growth | 130 MB |

- riskstream-postgres-1: memory peak 159.9 of 768.0 MB, CPU peak 17.2%
- riskstream-redis-1: memory peak 10.3 of 768.0 MB, CPU peak 9.5%
- riskstream-redpanda-1: memory peak 202.8 of 768.0 MB, CPU peak 25.1%

| Correctness | Value |
|---|---:|
| Acknowledged (201) | 1,495 |
| Persisted decisions | 1,495 |
| Lost acknowledged | **0** |
| Duplicate persisted | **0** |
| Persisted without a 201 seen by the client | 0 |
| Outbox events written | 1,495 |
| Decisions | {'APPROVE': 1428, 'DECLINE': 36, 'REVIEW': 31} |

Failures: none. API log errors: 0. Stopped by safety rule: no. Bodies exhausted: False.

Provisional target check (informative at this load): p95 130.0 ms vs 250 ms, success 1.0 vs 0.99.
