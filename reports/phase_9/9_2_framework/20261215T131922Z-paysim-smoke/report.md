# Phase 9.2 run: paysim smoke

Tag `0633374688`, started 2026-12-15T13:20:02.650188+00:00. Environment A (host processes), disposable database `riskstream_load_0633374688`. 722 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (40.2 s) that exited first.

Offered load: 1 user(s) x 1.0 req/s = 1.0 req/s for 60 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 59 | 59 |
| Successful | 59 (100.00%) | |
| Throughput | 1.02 req/s | |
| p50 | 40.00 ms | 43.64 ms |
| p95 | 110.00 ms | 76.25 ms |
| p99 | 140.00 ms | 135.25 ms |
| max | 141.06 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 257.20 / 133.50 / 279.90 MB |
| API private bytes start / end / peak | 646.80 / 703.90 / 704.00 MB |
| API CPU mean / peak | 2.60% / 10.50% |
| Host available RAM min / mean | 445 / 497 MB |
| Host CPU mean | 34.00% |
| Pagefile growth | 11 MB |

- riskstream-postgres-1: memory peak 147.3 of 768.0 MB, CPU peak 7.2%
- riskstream-redis-1: memory peak 9.1 of 768.0 MB, CPU peak 10.3%
- riskstream-redpanda-1: memory peak 202.6 of 768.0 MB, CPU peak 16.9%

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

Provisional target check (informative at this load): p95 110.0 ms vs 100 ms, success 1.0 vs 0.99.
