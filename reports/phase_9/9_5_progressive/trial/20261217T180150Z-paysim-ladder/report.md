# Phase 9.5 progressive load: paysim

Tag `6acf9f1087`, started 2026-12-17T18:02:24.208848+00:00. Environment A (host processes), one API process, disposable database `riskstream_load_6acf9f1087`. 918 MB RAM available when measurement started. Each level: 15 s warm-up (excluded) + 45 s measured, open model at 0.5 req/s per user. Load scorer key limit 10,000 req/s.

| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |
|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|
| 10 | 20 | 421 / 421 | 100.00% | 9.36 | 38.1 / 50.0 / 64.8 / 76 | 36.5 / 49.4 / 66.8 | 19.6% | 3.6% | 1 | 1 | NO ['throughput'] |

CPU percentages are of one core (the API is one Python process; 100% means one core is busy).

Errors in measured windows: none.
Load shed / rate limited increases: [(10, 0.0, 0.0)].

**Highest stable level: None req/s. First unstable: 10.** Stopped by safety rule: no.

Correctness over all levels: 554 acknowledged, 554 stored; lost 0, duplicate 0, stored without a 201 seen by the client 0. Outbox events: 554. API log errors: 0. Bodies reused with new ids: False.
