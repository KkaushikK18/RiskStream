# Phase 9.5 progressive load: paysim

Tag `ee32d969c3`, started 2026-12-17T17:51:20.490740+00:00. Environment A (host processes), one API process, disposable database `riskstream_load_ee32d969c3`. 703 MB RAM available when measurement started. Each level: 15 s warm-up (excluded) + 45 s measured, open model at 0.5 req/s per user. Load scorer key limit 10,000 req/s.

| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |
|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|
| 10 | 20 | 228 / 228 | 100.00% | 5.07 | 38.6 / 60.5 / 111.3 / 165 | 39.1 / 65.9 / 129.0 | 17.4% | 6.5% | 2 | 1 | NO ['throughput'] |

CPU percentages are of one core (the API is one Python process; 100% means one core is busy).

Errors in measured windows: none.
Load shed / rate limited increases: [(10, 0.0, 0.0)].

**Highest stable level: None req/s. First unstable: 10.** Stopped by safety rule: resource exhaustion: paging at 1032 pages/s averaged over 10 s (limit 1000).

Correctness over all levels: 351 acknowledged, 351 stored; lost 0, duplicate 0, stored without a 201 seen by the client 0. Outbox events: 351. API log errors: 0. Bodies reused with new ids: False.
