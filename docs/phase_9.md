# Phase 9 | Load, scale and failure testing

Phase 9 establishes three things about RiskStream on this laptop: how fast it runs, how much work it can
sustain, and how reliably it recovers when something fails. The decisions are recorded in
[Phase9Decisions.md](../Phase9Decisions.md). The targets and stop rules were written to
[configs/load.yaml](../configs/load.yaml) before the first measured run.

**Every number in this phase describes one 6 GB Windows laptop with a 2.8 GB Docker VM.** Numbers are reported
with the environment snapshot they were measured on. They are not cloud or production capacity.

## Decisions in force

| Topic | Decision |
|---|---|
| Tools | Locust (load and concurrent clients), psutil (host CPU, RAM, pagefile, process RSS), Playwright (real browsers), Prometheus only when memory allows, Grafana and MLflow stopped during measured runs |
| Install | `requirements-load.txt` or `pip install -e ".[load]"`. Host only, never in the Docker image. Locust runs in its own process because gevent patches the standard library |
| Environments, in order | A: host-run console stack (the capstone setup). B: Docker Compose `app` profile. C: one vs two replicas behind a load balancer, if memory allows |
| Datasets | Both, reported separately. PaySim for raw throughput, stress and infrastructure failures. IEEE-CIS for the capstone workflow: lifecycle, console concurrency, explanations, policy lab, drift, clock |
| Load levels | API: 1, 5, 10, 25, 50, 100 req/s, then upwards while stable. Console: 1, 3, 5, 10, 20, 50 users. At most 3 real browsers; Locust clients supply the rest |
| Durations | smoke 1 min, warm-up 2, baseline 5, each load level 10, spike and recovery 10, short soak 15, final local soak **60 min** (required), extended 2-4 h if resources allow |
| Destructive tests | Disposable database, topics and Redis DB only. The demonstration database is never used for failure injection |

## Stop rule

A measured run stops and reports resource exhaustion when available RAM stays below 250 MB for 5 consecutive
1-second samples, or when pagefile use grows more than 512 MB above its value at the start of the run. A run may
not start with less than 400 MB available. Implementation: [loadtest/safety.py](../loadtest/safety.py).

## Provisional targets

These are engineering targets at a sustainable workload stated in the final report. They are not results. A missed
target is investigated, optimised and retested. A revised target keeps the original value and its justification.

| Metric | Target |
|---|---|
| PaySim scoring p95 | ≤ 100 ms |
| IEEE-CIS scoring p95 | ≤ 250 ms |
| Scoring p99 | ≤ 500 ms |
| Successful requests | ≥ 99% |
| Lifecycle retrieval p95 | ≤ 1 s |
| Explanation p95 | ≤ 5 s |
| Policy lab p95 | ≤ 1 s |
| Performance monitoring p95 | ≤ 2 s |
| Drift monitoring p95 | ≤ 5 s |
| Event-to-screen delay p95 | ≤ 2 s |
| Event-stream reconnection p95 | ≤ 5 s |
| Worker recovery after restart | ≤ 30 s |

**Correctness requirements, fixed and never revised:** 0 lost acknowledged transactions after recovery,
0 duplicate persisted decisions, 0 unauthorised successful operations, 0 cross-scenario leakage, 0 premature
label exposure, 0 incorrect model routing, 0 historical decision mutation, 0 clock rewinds.

## Baseline before Phase 9 (15 December 2026)

All existing checks passed on the current stack before any Phase 9 code: ruff, the guide controller, the
console launcher check, dashboards, promtool, the full suite (482 passed, 5 skipped because they need a
disposable database), 7.5.10 lifecycle validation (58 passed), Phase 8 release validation (13 passed) and
8.5.14 console validation (60 passed, Edge browser). Single-run reference values: IEEE scoring through the
worker p50/p95/p99 29.7 / 40.9 / 62.5 ms, browser explanation 3,586 ms, browser drift 2,939 ms (1,881 ms in the
previous run). These were measured once each; Phase 9 measures their spread.

## Plan and status

| Part | Module | Status |
|---|---|---|
| 9.1 | Environment preparation and resource assessment | **in progress**: tooling and tests done; snapshot waits for the Locust/psutil install |
| 9.2 | Locust framework and workload generation | planned |
| 9.3 | Resource monitoring and evidence collection | planned |
| 9.4 | Baseline API performance benchmarking | planned |
| 9.5 | Progressive load and capacity testing | planned |
| 9.6 | Streaming pipeline throughput and consumer lag | planned |
| 9.7 | Console concurrency and browser performance | planned |
| 9.8 | Stress and spike testing | planned |
| 9.9 | Infrastructure failure injection and recovery | planned |
| 9.10 | Model serving and rollout overhead | planned |
| 9.11 | Containerized deployment benchmarking | planned |
| 9.12 | Horizontal scaling experiments | planned |
| 9.13 | Soak testing and memory leak investigation | planned |
| 9.14 | Bottleneck identification, optimization and retesting | planned |
| 9.15 | Final SLOs, capacity planning and validation report | planned |

The System Resilience and Performance Dashboard in the console (decision 10) is built after the Phase 9
evidence exists, so it shows measured results rather than placeholders.

## Things the code suggests will limit throughput

These are hypotheses from reading the code, to be confirmed or rejected by measurement.

- The console replay accepts at most 50 payments/s by contract, so saturation is measured on
  `POST /v1/ieee-cis/score`, `POST /v1/score` and the broker path.
- The scoring worker handles one message at a time over synchronous HTTP. At about 30 ms per call, one worker
  is limited to roughly 30 payments/s. The topics have 6 partitions.
- Each IEEE score runs two database transactions and stores the fields, 407 features and journal rows.
- The API runs 16 worker threads and a 16-connection pool, and sheds load above 64 requests in flight.
  Event streams are capped at 16 per process and each one queries PostgreSQL every 0.5 s.
- Explanations are serialized by a lock per process. Each drift request loads 1,000 feature vectors.

## 9.1 Environment preparation and resource assessment

Install the load tools once (you run this; nothing is installed for you):

```powershell
venv\Scripts\python.exe -m pip install -r requirements-load.txt
```

The dry-run on 15 December resolved locust 2.48.0 and psutil 7.2.2 for Python 3.14.3. All 17 packages,
including gevent 26.9.0 and pyzmq 27.3.0, are new to the venv. No installed package is upgraded or replaced.

Record the environment before every measured session:

```powershell
venv\Scripts\python.exe -m loadtest.environment
```

It writes `reports/phase_9/9_1_environment/<UTC stamp>-assessment.json` and `.md`: CPU, RAM, pagefile, disk,
the largest host processes, Docker VM size and every container's CPU and memory, the migration revision, model
artifacts and tool versions. It exits with code 3 when less than 400 MB is available, so a measured run cannot
start on a starved machine. Tests: `tests/unit/test_load_environment.py`.
