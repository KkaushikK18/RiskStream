# Phase 9.5 progressive load: paysim

Tag `7fbbff03d2`, started 2026-12-17T17:31:08.175198+00:00. Environment A (host processes), one API process, disposable database `riskstream_load_7fbbff03d2`. 894 MB RAM available when measurement started. Each level: 15 s warm-up (excluded) + 45 s measured, open model at 0.5 req/s per user. Load scorer key limit 10,000 req/s.

| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |
|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|
| 5 | 10 | 257 / 257 | 100.00% | 5.71 | 36.8 / 55.3 / 137.2 / 163 | 33.8 / 49.8 / 108.0 | 11.2% | 4.8% | 1 | 0 | yes |
| 10 | 20 | 465 / 465 | 100.00% | 10.33 | 37.3 / 59.1 / 72.3 / 96 | 34.1 / 56.0 / 73.3 | 22.4% | 5.2% | 2 | 2 | yes |

CPU percentages are of one core (the API is one Python process; 100% means one core is busy).

Errors in measured windows: none.
Load shed / rate limited increases: [(5, 0.0, 0.0), (10, 0.0, 0.0)].

**Highest stable level: 10 req/s. First unstable: None.** Stopped by safety rule: no.

Correctness over all levels: 927 acknowledged, 927 stored; lost 0, duplicate 0, stored without a 201 seen by the client 0. Outbox events: 927. API log errors: 0. Bodies reused with new ids: False.
