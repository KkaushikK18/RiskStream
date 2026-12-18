# Phase 9.5 progressive load: ieee

Tag `cc9feea030`, started 2026-12-17T18:49:09.418394+00:00. Environment A (host processes), one API process, disposable database `riskstream_load_cc9feea030`. 805 MB RAM available when measurement started. Each level: 120 s warm-up (excluded) + 600 s measured, open model at 0.5 req/s per user. Load scorer key limit 10,000 req/s.

| Offered req/s | Users | OK / requests | Success | Throughput req/s | Client p50 / p95 / p99 / max (ms) | Server p50 / p95 / p99 (ms) | API CPU mean | PG CPU mean | Max in flight | Max pool | Stable |
|---:|---:|---|---:|---:|---|---|---:|---:|---:|---:|---|
| 10 | 20 | 5,935 / 5,935 | 100.00% | 9.89 | 35.1 / 57.8 / 78.2 / 212 | 31.4 / 56.9 / 74.5 | 16.0% | 6.1% | 2 | 1 | yes |
| 25 | 50 | 15,083 / 15,083 | 100.00% | 25.14 | 37.1 / 73.3 / 117.9 / 584 | 33.1 / 69.5 / 109.5 | 40.2% | 11.9% | 6 | 4 | yes |
| 50 | 100 | 7,752 / 7,752 | 100.00% | 12.92 | 60.0 / 252.6 / 393.9 / 597 | 54.4 / 218.9 / 413.3 | 88.7% | 28.6% | 19 | 8 | NO ['throughput', 'p95'] |

CPU percentages are of one core (the API is one Python process; 100% means one core is busy).

Errors in measured windows: none.
Load shed / rate limited increases: [(10, 0.0, 0.0), (25, 0.0, 0.0), (50, 0.0, 0.0)].

**Highest stable level: 25 req/s. First unstable: 50.** Stopped by safety rule: resource exhaustion: paging at 1026 pages/s averaged over 60 s (limit 1000).

Correctness over all levels: 38,555 acknowledged, 38,567 stored; lost 0, duplicate 0, stored without a 201 seen by the client 12. Outbox events: 38,567. API log errors: 0. Bodies reused with new ids: False.
