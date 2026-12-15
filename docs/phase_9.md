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
| 9.1 | Environment preparation and resource assessment | **done** |
| 9.2 | Locust framework and workload generation | **done for API scoring** (PaySim, IEEE-CIS). Console users are built in 9.7, where their scenario preparation is needed |
| 9.3 | Resource monitoring and evidence collection | **done** |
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

### 9.1 result

Locust 2.48.0 and psutil 7.2.2 were installed; `pip check` reports no broken requirements. First snapshot,
[20261215T125625Z-assessment](../reports/phase_9/9_1_environment/20261215T125625Z-assessment.md), with only the
IDE and Docker running:

| Item | Value |
|---|---|
| CPU | 8 logical, 4 physical cores |
| RAM | 6,020 MB total, 859 MB available (85.7% used) |
| Pagefile | 1,729 of 12,288 MB in use |
| Docker VM | 8 CPUs, 2,846 MB; PostgreSQL 83 MB, Redis 9 MB, Redpanda 201 MB in use |
| Largest host consumers | Windows memory compression 651 MB, the WSL VM process 345 MB, the IDE about 715 MB across its processes, Defender 226 MB |

Available RAM moves by several hundred MB within minutes (859, 378, 700, 570 MB were observed in one session):
Windows compresses and trims memory continuously. The start check refused one run at 378 MB, which is the
rule working. Every report therefore records the available RAM at the moment measurement started.

## 9.2 Locust framework and workload generation

| File | Role |
|---|---|
| [loadtest/stack.py](../loadtest/stack.py) | Disposable environment: database `riskstream_load_<tag>` (migrated, app-role grants), run-only API keys for scorer, reader and labeler, the API on port 8100 started with the same CLI as the console launcher, Redis database 14. Refuses to drop any database not named `riskstream_load_*` |
| [loadtest/prepare.py](../loadtest/prepare.py) | Runs in its own process and exits before measurement: environment snapshot, database, PaySim history (steps 502–669, the 168-hour window before the first test step), request bodies |
| [loadtest/payloads.py](../loadtest/payloads.py) | PaySim test-period payments (steps 670+) with real account ids and a per-run transaction id; IEEE-CIS canonical replay rows under a per-run scenario. Written under `logs/` (dataset rows, git-ignored) |
| [loadtest/locustfile.py](../loadtest/locustfile.py) | `PaySimScorer` and `IEEEScorer`. Constant throughput per user; offered rate = users × rate. Every body is sent once; only a 201 counts as success |
| [loadtest/run.py](../loadtest/run.py) | One experiment end to end, then correctness queries and the report |

```powershell
venv\Scripts\python.exe -m loadtest.run --workload paysim --users 1 --rate 1 --duration 60 --label smoke
venv\Scripts\python.exe -m loadtest.run --workload ieee   --users 5 --rate 1 --duration 300 --part 9_4_baseline --label baseline
```

**Why preparation is a separate process.** Importing the data stack and collecting PaySim history raised the
orchestrator to about 300 MB, and that memory stayed resident during the first smoke runs (lowest available RAM
267 MB). With preparation in its own process the measuring process stays near 85 MB, and the lowest available
RAM in the same smoke rose to 391–445 MB.

**Isolation in Stage A.** The run uses its own database, scenario and transaction ids, API keys and Redis
database. No relay or consumer runs in 9.2–9.5, so the API's outbox rows stay in the disposable database and
nothing is published to Redpanda. PaySim features therefore come from PostgreSQL (`postgres_fallback`, recorded
on every prediction); the Redis path is measured separately because it needs the relay and feature consumer.

## 9.3 Resource monitoring and evidence collection

[loadtest/monitor.py](../loadtest/monitor.py) samples every second: available RAM, pagefile, host CPU, and the
API and Locust processes including their child processes (the venv `python.exe` is a launcher; the interpreter
is its child). Every fifth sample adds `docker stats` for the RiskStream containers. Each sample goes through the
stop rule; when it trips, Locust is terminated and the report says why.

Each report puts client latency (Locust) next to server latency (the difference between two scrapes of the API's
`riskstream_http_request_duration_seconds` histogram, interpolated as Prometheus does), and checks correctness
in the database: every 201 must be exactly one stored decision and one outbox event.

**Memory measure.** On Windows the working set (RSS) is trimmed under memory pressure: the PaySim API's RSS
fell from 257 MB to 134 MB during one minute while its private bytes (committed memory) rose from 647 MB to
704 MB. Reports carry both; leak analysis (9.13) uses private bytes.

### Smoke runs, 15 December 2026 (1 user × 1 req/s × 60 s, environment A)

Four one-minute runs checked the tooling. They are not baselines: 59 requests per run cannot support a p95 or p99.

| Run | Requests ok | Client p50 / p95 / p99 (ms) | Server p50 / p95 / p99 (ms) | Lost / duplicate | Lowest free RAM |
|---|---:|---|---|---|---:|
| [PaySim 1](../reports/phase_9/9_2_framework/20261215T130740Z-paysim-smoke/report.md) | 59 / 59 | 39 / 82 / 110 | 39 / 82 / 96 | 0 / 0 | 267 MB |
| [IEEE-CIS 1](../reports/phase_9/9_2_framework/20261215T131024Z-ieee-smoke/report.md) | 59 / 59 | 35 / 100 / 100 | 31 / 63 / 121 | 0 / 0 | 301 MB |
| [PaySim 2](../reports/phase_9/9_2_framework/20261215T131403Z-paysim-smoke/report.md) (lean orchestrator) | 59 / 59 | 38 / 98 / 169 | 40 / 76 / 191 | 0 / 0 | 391 MB |
| [IEEE-CIS 2](../reports/phase_9/9_2_framework/20261215T131629Z-ieee-smoke/report.md) (lean orchestrator) | 59 / 59 | 34 / 68 / 118 | 30 / 51 / 135 | 0 / 0 | 308 MB |
| [PaySim 3](../reports/phase_9/9_2_framework/20261215T131922Z-paysim-smoke/report.md) (private bytes) | 59 / 59 | 40 / 110 / 140 | 44 / 76 / 135 | 0 / 0 | 445 MB |

Every run stored exactly one decision and one outbox event per acknowledged request. No run tripped the stop
rule. Every disposable database was dropped afterwards. The PaySim p95 ranged from 82 to 110 ms across three
identical runs, around the 100 ms target; 9.4 measures it with enough requests to say which side it is on.
