# Phase 9.5 progressive load: paysim

Tag `1033b13410`, started 2026-12-17T18:04:32.196500+00:00. Environment A (host processes), one API process, disposable database `riskstream_load_1033b13410`. 849 MB RAM available when measurement started. Each level: 120 s warm-up (excluded) + 600 s measured, open model at 0.5 req/s per user. Load scorer key limit 10,000 req/s.

| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |
|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|
| 10 | 20 | 317 / 317 | 100.00% | 0.53 | 40.8 / 54.8 / 63.3 / 131 | 39.4 / 53.7 / 73.2 | 22.4% | 6.4% | 2 | 1 | NO ['throughput'] |

CPU percentages are of one core (the API is one Python process; 100% means one core is busy).

Errors in measured windows: none.
Load shed / rate limited increases: [(10, 0.0, 0.0)].

**Highest stable level: None req/s. First unstable: 10.** Stopped by safety rule: resource exhaustion: paging at 1074 pages/s averaged over 10 s (limit 1000).

Correctness over all levels: 1,493 acknowledged, 1,493 stored; lost 0, duplicate 0, stored without a 201 seen by the client 0. Outbox events: 1,493. API log errors: 0. Bodies reused with new ids: False.
