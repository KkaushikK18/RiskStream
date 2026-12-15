# Phase 9.4 run: ieee baseline-r3

Tag `57d52170cd`, started 2026-12-15T13:58:16.254950+00:00. Environment A (host processes), disposable database `riskstream_load_57d52170cd`. 804 MB RAM available when measurement started, of 6,020 MB; 8 logical CPUs. Preparation ran in a separate process (18.3 s) that exited first.

Offered load: 5 user(s) x 1.0 req/s = 5.0 req/s for 300 s.

| Measure | Client (Locust) | Server (API histogram) |
|---|---:|---:|
| Requests | 1,495 | 1,495 |
| Successful | 1,495 (100.00%) | |
| Throughput | 5.02 req/s | |
| p50 | 71.00 ms | 66.36 ms |
| p95 | 130.00 ms | 130.40 ms |
| p99 | 250.00 ms | 243.50 ms |
| max | 445.21 ms | |

Server percentiles are interpolated inside the API's histogram buckets, so they are approximate.

Server time by scoring stage, from per-payment trace durations (exact):

| Stage | Count | p50 | p95 | p99 |
|---|---:|---:|---:|---:|
| features_prepared | 1,495 | 0.40 ms | 0.69 ms | 0.99 ms |
| policy_applied | 1,495 | 0.07 ms | 0.11 ms | 0.18 ms |
| prediction_generated | 1,495 | 9.27 ms | 19.67 ms | 24.54 ms |

| Resource | Value |
|---|---:|
| API RSS start / end / peak | 291.80 / 130.70 / 297.00 MB |
| API private bytes start / end / peak | 698.30 / 710.10 / 710.30 MB |
| API CPU mean / peak | 9.50% / 42.10% |
| Host available RAM min / mean | 386 / 502 MB |
| Host CPU mean | 27.50% |
| Pagefile growth | 219 MB |

- riskstream-postgres-1: memory peak 163.1 of 768.0 MB, CPU peak 18.9%
- riskstream-redis-1: memory peak 12.2 of 768.0 MB, CPU peak 10.0%
- riskstream-redpanda-1: memory peak 203.5 of 768.0 MB, CPU peak 30.1%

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
