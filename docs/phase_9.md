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

The current configuration requires 400 MB available before starting. Stop below 250 MB
for five consecutive samples, above 1,000 hard page-ins/s averaged over 60 seconds,
above 5,000/s over 10 seconds or above 1,536 MB of pagefile growth. The original
512 MB threshold and revisions are documented under 9.5. See
[load.yaml](../configs/load.yaml) and [safety.py](../loadtest/safety.py).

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
| 9.4 | Baseline API performance benchmarking | **done**: both datasets meet the scoring targets at 5 req/s |
| 9.5 | Progressive load and capacity testing | **in progress**: PaySim done (stable to 25 req/s, knee below 50); IEEE-CIS stable to 25, 50 inconclusive (host paging) |
| 9.6 | Streaming pipeline throughput and consumer lag | [Single-worker experiments complete](phase_9_6.md), sustained capacity unverified |
| 9.7 | Console concurrency and browser performance | [measured](phase_9_7.md) through 50 attempted viewers and three guided cycles. Full admission and route targets through 10, overload above 16 streams |
| 9.8 | Stress and spike testing | [Diagnostic completed](phase_9_8.md). Full 10-minute spike and recovery blocked by paging |
| 9.9 | Infrastructure failure injection and recovery | [Verified in isolation](phase_9_9.md). Worker recovered in 20.653 and 20.605 s after session timeout tuning |
| 9.10 | Model serving and rollout overhead | [Measured](phase_9_10.md) in five isolated runs. Real challenger shadow only, temporary policy for canary testing |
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

## 9.4 Baseline API performance (done)

Plan: 5 users × 1 req/s = 5 req/s for 300 s, three runs per dataset, alternating datasets. Valid runs so far are in
[reports/phase_9/9_4_baseline](../reports/phase_9/9_4_baseline). Runs that cannot be used are kept, not
deleted, in `superseded_lockstep/`, `superseded_poisson_gap/` and `invalid_interference/`.

### Finding 1: the first six baselines measured the load generator, not the service

The first six runs used Locust's constant throughput, with all five users spawned in the same second. Each user
keeps its phase, so the five requests arrived together once a second:

| Arrival pattern (PaySim, 5 req/s) | Requests in flight when one starts | Gaps under 10 ms | Client p50 / p95 / p99 |
|---|---|---:|---|
| One user at 5 req/s (evenly spaced) | almost never | n/a | 37 / 77 / 200 ms |
| Five users, constant throughput (lockstep) | 0, 1, 2, 3, 4 in equal shares | 79.8% | 94 / 240 / 340 ms |
| Five users, exponential arrivals (independent) | 0 for 84.6% | 4.2% | 38 / 110 / 190 ms |

Under lockstep arrivals the fifth request of each burst waits behind four others, which doubles p50 at an average
load of only 5 req/s. Real payments arrive independently, so the default is now `--arrivals poisson`: each user
keeps an absolute schedule with exponential gaps, which gives a Poisson process whose rate does not depend on
response time. The first version waited an exponential gap after each response, which lowered the achieved rate
to 4.55 req/s; it was replaced. Every report now records the measured arrival pattern (gaps, and how many
requests were in flight when each one started), so a burst would be visible.

### Finding 2: commits are not the bottleneck at this load

A probe of the same PostgreSQL container from the host ([db-probe](../reports/phase_9/9_4_baseline/20261215T140504Z-db-probe.json)):

| Operation | p50 | p95 | Commits/s |
|---|---:|---:|---:|
| `SELECT 1` round trip | 1.5 ms | 2.1 ms | |
| Insert of about 4 KB + commit, 1 writer | 6.6 ms | 7.8 ms | 145 |
| Same, 5 concurrent writers | 8.3 ms | 11.8 ms | 558 |
| Same, 16 concurrent writers | 16.0 ms | 22.9 ms | 944 |

`synchronous_commit` and `fsync` are on, so every decision waits for a WAL flush of about 7 ms. Group commit
scales it to roughly 950 commits/s with 16 writers. Commits will matter at high load but not at 5 req/s.

### Finding 3: where a PaySim request spends its time (5 req/s, evenly spaced)

| Stage | p50 | p95 |
|---|---:|---:|
| Idempotency check (lookup) | 6.2 ms | 14.0 ms |
| History query (PostgreSQL fallback) | 11.2 ms | 23.2 ms |
| Feature derivation | 3.3 ms | 7.4 ms |
| Model inference | 1.6 ms | 3.6 ms |
| Persist (decision, features, outbox, commit) | 12.4 ms | 28.7 ms |

About 30 of the 34 ms median server time is database work. The model is under 2 ms. Under the lockstep bursts
the same stages each took about twice as long, and inference rose to 6.4 ms: the PaySim LightGBM bundle was
trained with `n_jobs=6` and `model_loader` resets only scikit-learn's `n_jobs`, so the booster keeps 6 OpenMP
threads per prediction. This is recorded for 9.14; nothing is changed during baselining.

### Finding 4: the measurement machine must be quiet

The first IEEE-CIS run with independent arrivals was stopped by the safety rule after 533 requests: pagefile use
grew 577 MB during the run (limit 512 MB) while a web browser started (about 850 MB across its processes).
Its p99 was 1.3 s. The run is kept in `invalid_interference/` and is not a baseline. Lost and duplicate
decisions were still 0. Baselines resume once only the IDE and Docker are running.

### Result: six valid baselines (15 December 2026)

Environment A (host processes), 5 req/s offered with independent arrivals, 300 s per run, only the IDE and Docker
running, PostgreSQL, Redis and Redpanda in Compose. Full table: [summary](../reports/phase_9/9_4_baseline/summary.md).

| Run | OK / requests | Throughput | Client p50 / p95 / p99 (ms) | Server p50 / p95 / p99 (ms) | Lost / dup |
|---|---|---:|---|---|---|
| [PaySim r1](../reports/phase_9/9_4_baseline/20261215T142913Z-paysim-baseline-r1/report.md) | 1,428 / 1,428 | 4.78 | 38 / 87 / 210 | 39 / 87 / 216 | 0 / 0 |
| [PaySim r2](../reports/phase_9/9_4_baseline/20261215T145021Z-paysim-baseline-r2/report.md) | 1,469 / 1,469 | 4.92 | 38 / 99 / 190 | 36 / 97 / 201 | 0 / 0 |
| [PaySim r3](../reports/phase_9/9_4_baseline/20261215T150221Z-paysim-baseline-r3/report.md) | 1,506 / 1,506 | 5.04 | 39 / 65 / 160 | 41 / 66 / 178 | 0 / 0 |
| [IEEE-CIS r1](../reports/phase_9/9_4_baseline/20261215T144442Z-ieee-baseline-r1/report.md) | 1,470 / 1,470 | 4.93 | 34 / 92 / 170 | 30 / 82 / 174 | 0 / 0 |
| [IEEE-CIS r2](../reports/phase_9/9_4_baseline/20261215T145643Z-ieee-baseline-r2/report.md) | 1,490 / 1,490 | 4.99 | 34 / 86 / 150 | 30 / 81 / 158 | 0 / 0 |
| [IEEE-CIS r3](../reports/phase_9/9_4_baseline/20261215T150839Z-ieee-baseline-r3/report.md) | 1,525 / 1,525 | 5.11 | 35 / 48 / 67 | 30 / 49 / 72 | 0 / 0 |

Pooled over every successful request of the three runs (nearest rank, client side):

| Dataset | Requests | p50 | p95 | p99 | Max | p95 target | p99 target | Success |
|---|---:|---:|---:|---:|---:|---|---|---:|
| PaySim | 4,403 | 38.5 ms | **78.8 ms** | **194.4 ms** | 1,243 ms | ≤ 100 ms **met** (every run) | ≤ 500 ms **met** | 100% |
| IEEE-CIS | 4,485 | 34.7 ms | **68.4 ms** | **147.7 ms** | 290 ms | ≤ 250 ms **met** (every run) | ≤ 500 ms **met** | 100% |

**Correctness:** 8,888 acknowledged decisions, 8,888 stored, 8,888 outbox events. 0 lost, 0 duplicate, no request
failed, no run tripped the safety rule, and every disposable database was dropped.

**Server time by stage** (median of the three runs):

| PaySim stage | p50 | p95 | IEEE-CIS stage | p50 | p95 |
|---|---:|---:|---|---:|---:|
| idempotency check | 6.2 ms | 16.9 ms | feature transform | 0.36 ms | 0.64 ms |
| history query | 11.3 ms | 24.8 ms | model prediction | 2.8 ms | 5.1 ms |
| feature derivation | 3.4 ms | 7.7 ms | policy | 0.05 ms | 0.09 ms |
| model inference | 1.7 ms | 3.7 ms | remaining ~27 ms: two database transactions (lookup; store fields, features, trace, outbox) | | |
| persist | 12.6 ms | 29.3 ms | | | |

**How to read these numbers.**
- At 5 req/s both services meet every provisional scoring target with a wide margin. This is a light load (about
  16% of requests overlapped another); it is the reference for 9.5, not a capacity figure.
- The database dominates: about 30 of the 34 ms PaySim median and about 27 of the 30 ms IEEE-CIS median. The models
  take 1.7 ms and 2.8 ms.
- **Run-to-run spread is large in the tail.** p95 ranged 65–99 ms (PaySim) and 48–92 ms (IEEE-CIS) between identical
  runs, p99 67–210 ms. Five-minute runs on this laptop resolve p95 to roughly ±20 ms; differences smaller than
  that in later parts are not evidence.
- **The first minute is slower.** Pooled first-minute p95 was 148 ms (PaySim) and 97 ms (IEEE-CIS), against 68 ms
  and 62 ms for minutes 2–5. These runs had no warm-up; from 9.5 on, each measured level starts after the
  2-minute warm-up in `configs/load.yaml` and the first minute is reported separately.
- **One stall.** PaySim r3 had three requests of 0.9–1.2 s within one second at 48 s, in the run whose pagefile
  grew 234 MB (within the 512 MB limit). No other run exceeded 583 ms. It is kept because the stop rule did not
  trip, and it shows how this machine's memory pressure appears in the tail.
- PaySim features came from PostgreSQL in every run (`postgres_fallback`: no relay or feature consumer in Stage A
  API tests). The Redis feature path is measured with the streaming pipeline in 9.6.

## 9.5 Progressive load and capacity (in progress)

**Tooling:** [loadtest/ladder.py](../loadtest/ladder.py). One API process and one disposable database for the
whole ladder; each level runs its own Locust process for 120 s warm-up (excluded from every number) plus 600 s
measured. Only requests that start inside the measured window count. The API's histograms are scraped at the
window's start and end, and `/metrics` is read every 5 s for requests in flight, database pool use, load
shedding and rate limiting. Open model: users = offered ÷ 0.5 req/s, each on its own exponential schedule, so the
offered rate does not depend on latency up to about 2 s.

**Rules, written to `configs/load.yaml` before the first ladder run:** levels 10, 25, 50, 100 req/s, then ×1.5
while stable, up to 400 req/s. A level is stable when success ≥ 99%, successful throughput ≥ 95% of offered and
client p95 ≤ the provisional target. The first unstable level is measured in full, then the ladder stops.

**Two settings that differ from production, recorded in every report:**
- The load scorer key gets a 10,000 req/s per-key limit. The production limit (200 req/s, burst 400 per API key)
  is a fairness rule for one client, not service capacity, and would otherwise cap the ladder at 200 req/s.
- PaySim's test period has 68,526 rows, fewer than the ladder sends. Rows are reused in a cycle with unique ids
  (`<id>_L<level>p<pass>`). IEEE-CIS features do not depend on the id. A reused PaySim payment also sees its
  earlier copies in the account history, so its feature values differ from training; the work per request
  (one history query, one model call, one commit) is the same kind.

**Trial (tooling check, 15 s + 45 s per level):** PaySim at 5 and 10 req/s, all 722 requests 201, p95 55 and
59 ms, 0 lost, 0 duplicate. Kept under `9_5_progressive/trial/`.

### Finding: the stop rule fired on pagefile growth that was not paging

The first full PaySim ladder was stopped during its first level (10 req/s) when pagefile use grew 531 MB (limit
512 MB). Two things were wrong:

1. **Lost evidence.** The safety stop killed Locust before it flushed its request log, so the level had 3,336
   stored decisions but 0 logged requests. The log is now line-buffered. Correctness still held: 3,336 stored,
   0 duplicate, every one with an outbox event.
2. **The rule measured the wrong thing.** Pagefile use also grows when Windows moves idle memory of other
   processes out of RAM, without reading anything back. The rule now watches hard page-ins
   (`\Memory\Pages Input/sec` from Windows' `typeperf`): it stops a run when they average more than 1,000 pages/s
   (about 4 MB/s) over 10 s. The pagefile-growth limit stays as a backstop, raised from 512 to 1,536 MB.
   The original value is kept in `configs/load.yaml`. These rules were changed before any valid 9.5 data existed.

The run is kept in `9_5_progressive/invalid_interference/`.

### Finding: the machine pages under a 10 req/s load

With the page-in rule in place, a 10 req/s trial was stopped after 45 s: page-ins averaged 1,032 pages/s over
10 s (mean 558, peak 2,748), with 439–480 MB available. With no load the same counter reads 0–30 pages/s. The
scoring results inside that window were still good (p95 60 ms), but the API's memory is being read back from
disk while it works: it has about 730 MB committed and a working set of only 135–270 MB.

Memory committed on the machine at that point: about 12.7 GB, against 6 GB of RAM. Large consumers not part of
RiskStream:

| Process | Committed memory | Note |
|---|---:|---|
| Docker's WSL VM (`vmmemWSL`) | about 2,940 MB | sized for 2.8 GB; the three containers use about 400 MB |
| Oracle Database XE (`oracle.exe`, service `OracleServiceXE`, automatic start) | about 750 MB | not used by RiskStream |
| IDE (several processes) | about 900 MB | needed |

Measured load runs cannot continue until the machine stops paging at low load; otherwise 9.5 would measure the
pagefile, not RiskStream.

### Stop rule revised again (before any valid ladder data)

After Oracle XE was stopped (about 750 MB freed), a 10 req/s check passed with page-ins averaging 25/s. The next
full ladder was then stopped in its first level by the 10-second page-in rule at 1,074 pages/s, while its p95
was 55 ms and no request exceeded 131 ms. A 3-second burst of up to 11,785 pages/s was also seen with no load at
all. Short bursts are normal on this machine; sustained paging is what distorts results. The rule now stops a run
when page-ins average above 1,000/s over **60 s**, or above **5,000/s over 10 s**. The originals (10 s) are kept
in `configs/load.yaml`. Both stopped runs are in `9_5_progressive/invalid_interference/`.

A level stopped early is now measured over the part that ran (`measured_seconds`, `partial`), instead of dividing
its successes by the full 600 s.

### Result: PaySim ladder (17 December 2026), [report](../reports/phase_9/9_5_progressive/20261217T180840Z-paysim-ladder/report.md)

| Offered | OK / requests | Throughput | Client p50 / p95 / p99 / max | Server p95 | API CPU (1 core = 100%) | PostgreSQL CPU | Max in flight / pool | Stable |
|---:|---|---:|---|---:|---:|---:|---|---|
| 10 req/s | 5,999 / 5,999 | 10.00 | 38 / 54 / 71 / 190 ms | 50 ms | 21% | 5% | 3 / 3 | yes |
| 25 req/s | 14,702 / 14,703 | 24.50 | 44 / 84 / 132 / 323 ms | 75 ms | 52% | 11% | 9 / 5 | yes |
| 50 req/s | 30,132 / 30,139 | 50.22 | 110 / **421** / 940 / 1,248 ms | 437 ms | **118%** (peak 190%) | 26% | 43 / 11 | **no** (p95) |

- **Highest stable level 25 req/s; first unstable 50 req/s.** At 50 req/s every request was still served
  (99.98% success, throughput 50.2 req/s, no load shedding, pool at most 11 of 16), but p95 rose fivefold to
  421 ms against the 100 ms target. Per minute, p95 stayed between 317 and 528 ms (one minute 995 ms): a steady
  queue, not a collapse.
- **The limit is the API process's CPU.** It averaged 118% of one core at 50 req/s, from 52% at 25 req/s. One
  Python process does most of its work holding the interpreter lock, so it cannot use more than about one core
  for that work. PostgreSQL used 26% of a core and the database pool never filled. Capacity for this process is
  therefore a little under 50 req/s for PaySim with PostgreSQL features.
- **13 connection errors (`HTTP 0`)** across the 25 and 50 req/s levels, each 3–40 ms long. None of them reached
  the application (no stored decision without a 201). They are client-side connection failures, to be explained
  in 9.14 before they are called a server error.
- **Correctness:** 60,973 acknowledged, 60,973 stored, 60,973 outbox events. 0 lost, 0 duplicate.

### Result: IEEE-CIS ladder (17 December 2026), [report](../reports/phase_9/9_5_progressive/20261217T184820Z-ieee-ladder/report.md)

| Offered | OK / requests | Throughput | Client p50 / p95 / p99 / max | Server p95 | API CPU | PostgreSQL CPU | Max in flight / pool | Stable |
|---:|---|---:|---|---:|---:|---:|---|---|
| 10 req/s | 5,935 / 5,935 | 9.89 | 35 / 58 / 78 / 212 ms | 57 ms | 16% | 6% | 2 / 1 | yes |
| 25 req/s | 15,083 / 15,083 | 25.14 | 37 / 73 / 118 / 584 ms | 70 ms | 40% | 12% | 6 / 4 | yes |
| 50 req/s, **152 s only** | 7,580 / 7,580 | 49.83 | 61 / **254** / 394 / 597 ms | 219 ms | 89% | 29% | 19 / 8 | no (p95 by 4 ms), **not conclusive** |

- **Highest stable level 25 req/s.** The 50 req/s level was stopped by the safety rule 152 s into its measured
  window (page-ins 1,026/s over 60 s; available RAM fell to 188 MB). Its p95 of 254 ms is 4 ms above the 250 ms
  target, measured while the machine paged, so 50 req/s is neither shown stable nor shown unstable.
- IEEE-CIS costs less API CPU per request than PaySim (89% against 118% of a core at 50 req/s) because it has no
  history query and no feature derivation in Python. Model prediction p50/p95 over all 38,567 requests: 3.3 / 9.0 ms;
  feature transform 0.4 / 0.7 ms.
- **Correctness:** 38,555 acknowledged, 38,567 stored. The 12 extra were in flight when the safety stop ended the
  load generator: committed by the API, never acknowledged to the client. 0 lost, 0 duplicate.

### Finding: the Docker VM's file cache is what pages

During the IEEE ladder the database grew by about 10 KB per payment (fields, features, trace, outbox). Inside
the Docker VM (2,846 MB) the Linux file cache held 1,885 MB, while Windows kept only about 370 MB of the VM in
RAM. As PostgreSQL touches its files, the VM's cached pages are read back from the Windows pagefile, which is the
sustained paging that stopped the run. Neither the API (about 750 MB committed, flat across levels) nor Locust
(under 80 MB) grew.

The fix is outside the project: cap the VM and let it return its cache to Windows (`.wslconfig`). Waiting for
the user's approval before changing it.

## 9.6 Streaming throughput and lag

The [streaming experiments](phase_9_6.md) cover both datasets, ID-level
delivery reconciliation, measured consumer lag and a delayed worker start.
See the [comparison table](../reports/phase_9/9_6_streaming/summary.md).
Longer sustained capacity and failure tests remain separate.
