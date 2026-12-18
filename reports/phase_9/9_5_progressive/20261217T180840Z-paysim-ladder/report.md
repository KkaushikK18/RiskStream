# Phase 9.5 progressive load: paysim

Tag `45e0506e36`, started 2026-12-17T18:09:14.731679+00:00. Environment A (host processes), one API process, disposable database `riskstream_load_45e0506e36`. 649 MB RAM available when measurement started. Each level: 120 s warm-up (excluded) + 600 s measured, open model at 0.5 req/s per user. Load scorer key limit 10,000 req/s.

| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |
|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|
| 10 | 20 | 5,999 / 5,999 | 100.00% | 10.00 | 38.4 / 53.8 / 70.8 / 190 | 37.4 / 50.0 / 71.4 | 21.3% | 5.0% | 3 | 3 | yes |
| 25 | 50 | 14,702 / 14,703 | 99.99% | 24.50 | 43.7 / 84.3 / 131.7 / 323 | 42.6 / 75.4 / 125.4 | 52.3% | 11.2% | 9 | 5 | yes |
| 50 | 100 | 30,132 / 30,139 | 99.98% | 50.22 | 110.2 / 421.4 / 939.7 / 1,248 | 96.5 / 437.4 / 824.6 | 117.5% | 26.3% | 43 | 11 | NO ['p95'] |

CPU percentages are of one core (the API is one Python process; 100% means one core is busy).

Errors in measured windows: {25: {'HTTP 0': 1}, 50: {'HTTP 0': 7}}.
Load shed / rate limited increases: [(10, 0.0, 0.0), (25, 0.0, 0.0), (50, 0.0, 0.0)].

**Highest stable level: 25 req/s. First unstable: 50.** Stopped by safety rule: no.

Correctness over all levels: 60,973 acknowledged, 60,973 stored; lost 0, duplicate 0, stored without a 201 seen by the client 0. Outbox events: 60,973. API log errors: 0. Bodies reused with new ids: False.
