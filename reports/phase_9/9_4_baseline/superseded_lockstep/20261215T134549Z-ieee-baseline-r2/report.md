# Phase 9.4 run: ieee baseline-r2

Tag `44837311ae`, started 2026-12-15T13:46:08.195624+00:00. Environment A (host processes), disposable database `riskstream_load_44837311ae`. 838 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (18.3 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,495 | 1,495 |
| Successful | 1,495 (100.00%) | |
| Throughput | 5.02 req/s | |
| p50 | 69.00 ms | 65.09 ms |
| p95 | 160.00 ms | 143.61 ms |
| p99 | 280.00 ms | 266.41 ms |
| max | 477.93 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 291.20 / 205.60 / 296.40 MB |
| API private bytes start / end / peak | 697.90 / 709.80 / 709.90 MB |
| API CPU mean / peak | 8.90% / 44.00% |
| Host available RAM min / mean | 339 / 525 MB |
| Host CPU mean | 27.10% |
| Pagefile growth | -107 MB |

- riskstream-postgres-1: memory peak 163.2 of 768.0 MB, CPU peak 11.6%
- riskstream-redis-1: memory peak 10.7 of 768.0 MB, CPU peak 8.7%
- riskstream-redpanda-1: memory peak 215.3 of 768.0 MB, CPU peak 33.5%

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

Provisional target check (informative at this load): p95 160.0 ms vs 250 ms, success 1.0 vs 0.99.
