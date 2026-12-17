# Phase 9.5 progressive load: paysim

Tag `efe49c6980`, started 2026-12-17T17:34:14.694157+00:00. Environment A (host processes), one API process, disposable database `riskstream_load_efe49c6980`. 973 MB RAM available when measurement started. Each level: 120 s warm-up (excluded) + 600 s measured, open model at 0.5 req/s per user. Load scorer key limit 10,000 req/s.

| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |
|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|
| 10 | 20 | 0 / 0 | 0% | 0.00 | n/a / n/a / n/a / n/a | 44.5 / 86.9 / 144.2 | 24.9% | 6.1% | 4 | 4 | NO ['success_rate', 'throughput', 'p95'] |

CPU percentages are of one core (the API is one Python process; 100% means one core is busy).

Errors in measured windows: none.
Load shed / rate limited increases: [(10, 0.0, 0.0)].

**Highest stable level: None req/s. First unstable: 10.** Stopped by safety rule: resource exhaustion: pagefile use grew 531 MB during the run (limit 512 MB).

Correctness over all levels: 0 acknowledged, 3,336 stored; lost 0, duplicate 0, stored without a 201 seen by the client 3336. Outbox events: 3,336. API log errors: 0. Bodies reused with new ids: False.
