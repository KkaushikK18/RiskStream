# RiskStream notes: Redis cold start and the faster bootstrap

## Q: After a laptop / Docker restart, do I have to run the Redis command again by hand?

No. The rebuild starts on its own.

What I saw after the restart:

- All 10 containers came back by themselves about 3 minutes after Docker
  started. They are set to `restart: unless-stopped`.
- Redis started empty, so the `feature-consumer` container began rebuilding it:
  the rebuild lock was held, 70,038 keys were written so far, and the store was
  not marked ready yet.
- After the rebuild the API switches to Redis features automatically. Until
  then, scoring works from PostgreSQL.

### How to watch it finish

```powershell
python -m riskstream.cli stream-status
```

- Look for `"usable": true`.
- Or open http://127.0.0.1:8000/health/ready and wait for `online_features: ok`.
- Or follow the consumer's log until it prints `Online store bootstrapped`:

```powershell
docker compose logs -f feature-consumer
```

### When you do need to act

1. **You stopped the containers before restarting** (`docker compose stop` or
   `down`). They stay stopped. Start them again, and the rebuild runs
   automatically:

   ```powershell
   docker compose --profile app --profile observability --profile mlflow up -d
   ```

2. **You run the processes from the venv instead of Docker** (as in the Phase 4
   live test). Then rebuild Redis yourself:

   ```powershell
   python -m riskstream.cli online-bootstrap
   ```
---

## Q: Why did a cold start with an empty Redis take about 9 minutes?

### Where the 562 seconds went (before the fix)

Reconstructed from Redis key counts sampled every 10–35 seconds during the
restart test, plus the bootstrap's own log (not timed per stage at that point).

| stage | time | what it does |
|---|---:|---|
| Detect the empty Redis, restart the container | ~15 s | the consumer notices on its next heartbeat and exits |
| Export 6.26M rows from PostgreSQL | ~33 s | from the bootstrap log |
| Destination lifetime stats, 2.68M accounts | ~45 s | compute per account, write 32,768 hashes |
| Origin lifetime stats, 6.25M accounts | ~2 min | same work, 2.3 times as many accounts |
| **Window hashes, 229,604 accounts, plus duplicate markers** | **~5.5 min** | **the slow part** |

### Why the window stage was slow

`_write_windows` in `src/riskstream/features/online_bootstrap.py` split the data
with `partition_by("dest_id")`. That created 229,604 tiny Polars DataFrames, one
per destination account, and looped over each one row by row in Python.
Creating a DataFrame costs about a millisecond regardless of size, so 229,604 of
them added up to minutes. The Redis writes themselves were pipelined and cheap.

The lifetime stages had a smaller version of the same problem: they went
through 8.9M accounts one at a time in Python to format strings like
`total|last|cnt_last|prev`.

### Two other factors

- **Data size:** PaySim has 8.9M accounts because 99.85% of senders appear only
  once. Each one still needs its stats stored for training/serving parity.
- **Docker is slower:** the same bootstrap took 276 s from the venv in Phase 4
  and 517 s inside the container. The container shares the 2.8 GB Docker VM
  with PostgreSQL and Redis while running at about 350% CPU. Which resource is
  the bottleneck was not confirmed.

### Options considered

1. **Make the bootstrap code faster** (chosen). Build Redis field strings and
   bucket groupings with Polars column operations instead of Python loops.
2. **Let Redis save to disk** so a restart loads a snapshot. Not done: the
   snapshot could be behind the Kafka offsets already committed, which would
   silently lose events unless offsets are stored inside Redis too.
3. **Leave it as is.** It only happens when Redis loses its data, and scoring
   stays correct (from PostgreSQL) during the rebuild.

---

## Faster bootstrap: results

The bootstrap is about 4 times faster. After a Redis restart, Redis features
come back in **199 seconds instead of 562**, still with no manual step, and the
rebuilt data is identical to before.

### Per stage (same snapshot, same Redis)

| stage | before | after |
|---|---:|---:|
| destination lifetime stats (2.68M accounts) | 25 s | 10 s |
| origin lifetime stats (6.26M accounts) | 68 s | 26 s |
| window hashes (232,762 accounts) | 74 s | 4 s |
| **all write stages** | **174 s** | **45 s** |

### Real recovery inside Docker

| measurement | before | after |
|---|---:|---:|
| bootstrap inside the `feature-consumer` container | 517 s | **121 s** |
| Redis restarted empty → `"usable": true` | 562 s | **199 s** |
| consumer peak memory | 876 MB | 851 MB |

The 199 s includes the 40-second export from PostgreSQL, about 15 s to notice
the empty Redis and restart the consumer, and a few seconds for the relay and
consumer to report in.

### What changed

- **Before:** each of the 9 million accounts was formatted one at a time in
  Python and handed to the Redis client library. Most of the time went there,
  not into Redis.
- **After:** the Redis commands are built as raw protocol text with Polars
  column operations, then streamed in 8 MB chunks over one connection (the way
  `redis-cli --pipe` loads data). Python handles one string per Redis command,
  not one per account.

### How correctness was checked

- **Same output as before:** on the real data, 2,800 sampled keys and 119,957
  fields matched the old code exactly. A new test also compares the two byte for
  byte on synthetic data.
- **After the real rebuild:** Redis and PostgreSQL agree for step 613, with
  0 mismatches.
- **Tests:** all 192 pass, including new ones for non-ASCII account IDs and for
  the lock behaviour below.

### Further speedups not done

About two thirds of the remaining 121 s is the 40-second PostgreSQL export and
the 50-second origin stage. Only Redis persistence would remove the rebuild
itself, and that needs offsets stored in Redis to stay correct (see option 2
above).

---

## Problems found along the way, and their status

| # | problem | fix | evidence |
|---|---|---|---|
| 1 | The first faster version ran out of memory in the container: it built commands for all 6.26M origin accounts at once, and Linux killed it at the 1.5 GB limit. | **Fixed.** Commands are built in 8 groups. | Real rebuild in the container: peak 851 MB of 1.5 GB, 0 restarts, not killed. |
| 2 | A killed rebuild blocked recovery for up to 30 minutes: the dead process kept its lock for the full 30-minute expiry, so the restarted container waited. | **Fixed.** The lock expires after 30 s and is renewed every 10 s while a rebuild runs. | Two new tests: a dead process's lock expires and the next rebuild proceeds; a long rebuild keeps its lock. |
| 3 | 34 leftover test topics filled Redpanda's partition limit, so a Kafka test hung instead of failing. | **Fully fixed.** Fast failure with a clear message, the per-run topic leak fixed, and automatic safe cleanup of killed runs (details below). | Two full runs: 209 passed, 0 topics left; killed-run leftovers removed automatically. |

### Problem 3, fully fixed: automatic leftover cleanup

**What it is.** Kafka integration tests create temporary topics (and Redis test
keys) and delete them at the end. A run killed partway through (Ctrl+C, crash)
skipped that cleanup, and the leftovers piled up until Redpanda's partition
limit was full (it holds roughly 8 test runs' worth on this single-core broker).

**A second cause, found while fixing it.** Even *normal* runs were leaking
12 topics each. The test deleted its topics with an `AdminClient` that was
garbage-collected before the delete request reached the broker. This is why the
partition limit filled up so fast. Fixed by keeping the client alive and
waiting for each delete to finish.

**How it works now.** Before integration tests start, a cleanup step
(`tests/integration/conftest.py` + `leftovers.py`) deletes leftovers from killed
runs. Safety rules, each of which alone protects real data:

1. **Exact names only.** Test topics are named
   `test.<unix seconds>.<8 hex>.<kind>`, test Redis keys `rs:test:<unix seconds>:<8 hex>:…`.
   Real `transactions.*` topics and the real `rs:v1:*` keys can never match;
   look-alike names (e.g. `test.foo`) are left alone.
2. **Age guard.** Only leftovers older than 10 minutes are deleted (the time is in
   the name), so a test run still in progress in another terminal is never touched.
3. **Redis database 0 is refused** outright: that is the real online store.

Cleanup failures only produce a warning; they never hide real test results.

**Verified.**

| check | result |
|---|---|
| 16 safety unit tests (real names never selected, look-alikes, newline trick, db 0 refused) | pass (one caught a real bug: `$` in a regex also matched a name ending in a newline; fixed with `fullmatch`) |
| two full test runs in a row | 209 passed each, **0 test topics left** (before: 12 leaked per run) |
| test run killed with `Stop-Process -Force` | left 4 topics + 134 Redis keys |
| next run immediately after | left them alone (younger than 10 min) |
| next run after 10 minutes | deleted all 4 topics and 134 keys; the 4 real `transactions.*` topics and the 318,783 real store keys untouched |

No manual cleanup command is needed any more.

---

# Change log

Each entry: which phase it belongs to, what was there before, what problem that
caused, what changed, and how it was checked.

## 1. Faster Redis bootstrap

- **Phase:** 5 follow-up (the online store from Phase 4, running in the Phase 5 containers).
- **Before:** `online-bootstrap` formatted each of about 9 million accounts one at a
  time in Python and sent them through the Redis client library.
- **Problem:** after every Docker or laptop restart Redis came back empty, and Redis
  features were unusable for 562 s (about 9 minutes). The API stayed correct by falling
  back to PostgreSQL, but slower.
- **Change:** Redis commands are built as raw protocol text with Polars column operations
  and streamed in 8 MB chunks over one connection (like `redis-cli --pipe`).
  Files: `src/riskstream/features/online_bootstrap.py`, `scripts/bench_bootstrap.py`.
- **Result:** recovery 562 s → 199 s; bootstrap in the container 517 s → 121 s;
  peak memory 851 MB. Output identical to the old code (2,800 keys / 119,957 fields
  compared), 0 mismatches against PostgreSQL for step 613.

## 2. Out of memory in the first faster version

- **Phase:** 5 follow-up (part of change 1).
- **Before:** the new writer built the commands for all 6.26M origin accounts at once.
- **Problem:** the feature-consumer container was killed at its 1.5 GB limit (exit 137).
- **Change:** lifetime stats are built and sent in 8 bucket groups.
- **Result:** peak 851 MB, no restarts.

## 3. Rebuild lock held by a dead process

- **Phase:** 5 follow-up (part of change 1).
- **Before:** the rebuild lock in Redis expired after 30 minutes.
- **Problem:** if a rebuild was killed, the restarted container waited up to 30 minutes
  for the dead process's lock.
- **Change:** the lock is a 30 s lease renewed every 10 s while the rebuild runs.
- **Result:** two tests: a dead lock expires and the next rebuild proceeds; a long rebuild keeps its lock.

## 4. Leftover test topics filled Redpanda

- **Phase:** 4 test infrastructure (found during the Phase 5 follow-up).
- **Before:** Kafka integration tests deleted their topics with an `AdminClient` that was
  garbage-collected before the delete reached the broker, and killed runs skipped cleanup.
- **Problem:** 12 topics leaked per normal run; after a few runs Redpanda's partition limit
  was full and a Kafka test hung instead of failing.
- **Change:** the client is kept alive until each delete finishes; topic names carry a
  timestamp (`test.<unix seconds>.<8 hex>.<kind>`); a cleanup step before integration
  tests removes leftovers older than 10 minutes, matching exact patterns only, and refuses
  Redis database 0. Files: `tests/integration/conftest.py`, `tests/integration/leftovers.py`.
- **Result:** 209 passed twice in a row with 0 leftovers; a killed run's 4 topics and
  134 keys were removed automatically after 10 minutes; real data untouched.

## 5. Phase 6: monitoring, alerts, dashboards, runbooks

- **Phase:** 6.
- **Before:** Prometheus scraped the app and Redpanda, Grafana had only a data source.
  There were no alert rules, no dashboards, no Redis or PostgreSQL server metrics, and
  JSON logs did not say which service wrote them.
- **Problem:** nobody would notice a failure (Redis down, consumer stuck, 5xx errors)
  unless they were looking at logs, and there was no documented response.
- **Change:**
  - `infrastructure/prometheus/alerts.yml`: 4 recording rules and 22 alerts, each with a
    severity and a runbook link; promtool unit tests in `tests/alerts_test.yml`.
  - redis-exporter and postgres-exporter containers; PostgreSQL role `riskstream_monitor`
    (statistics only, no table access).
  - New API gauges: `riskstream_online_store_usable`, `riskstream_online_store_state{reason}`,
    `riskstream_db_pool_capacity`.
  - Three Grafana dashboards generated by `scripts/build_dashboards.py`;
    `scripts/check_dashboards.py` runs every query against the live Prometheus.
  - JSON logs now include `service`, `instance`, `environment`.
  - Docs: `docs/monitoring.md`, `docs/incident_runbooks.md`, ADR 0010.
- **Result:** 8/8 targets up, 26 rules healthy, 89 panel queries with 0 errors,
  3 dashboards provisioned; pausing Redis fired RedisDown (1 min) and OnlineStoreUnusable
  (10 min); stopping the relay fired ServiceDown; all resolved after recovery.
  232 tests pass.

### Problems found while verifying Phase 6

| # | before | problem | fix |
|---|---|---|---|
| 5a | `roles.sql` removes the right to connect to the database from everyone, then gives it back to the app role only | postgres-exporter could log in but not open the database, so `pg_up` was 0 and PostgresDown fired while PostgreSQL was healthy | `GRANT CONNECT ON DATABASE riskstream TO riskstream_monitor`; a test checks every login role has the grant |
| 5b | redis-exporter waited up to 15 s for Redis; Prometheus gives a scrape 5 s | with Redis paused the whole scrape timed out, `redis_up` vanished, and RedisDown never fired (only "exporter down") | exporter timeouts set to 2 s; the scrape now returns `redis_up 0` in about 2 s; a test checks the timeouts stay below 5 s |
| 5c | the 5xx-ratio and fallback-ratio rules divided "errors" by "all requests" | with no errors yet the error series does not exist, so the ratio was empty instead of 0 and its graph was blank | the rules use `or vector(0)` for the error side |
## 6. Grafana dashboard fixes after review

- **Phase:** 6 (found by checking dashboard screenshots).
- **Before:** stat panels read a range query and showed the last value seen in the
  hour; quantiles were shown however few requests there were; the decisions graph was
  stacked with an almost transparent fill.
- **Problem:** the API board showed `/v1/score p95 = 1.900 s` in red while idle. It came
  from only 8 requests, one of which took 1.1 s, and the panel kept showing it 10 minutes
  later. The 5xx ratio showed two boxes. The decisions graph looked like everything was
  REVIEW (really 798 APPROVE, 5 DECLINE, 0 REVIEW). Flat panels had axes like 10000%.
- **Change:** quantiles only with at least 20 requests in the window ("no traffic"
  otherwise); stats show the current value; `sum(...) or vector(0)` gives one series;
  decisions not stacked plus a separate "Declines and reviews" panel; fixed axis ranges;
  `ApiHighLatency` alert ignores fewer than 0.1 req/s.
  Files: `scripts/build_dashboards.py`, `infrastructure/prometheus/alerts.yml`,
  `infrastructure/prometheus/tests/alerts_test.yml`, `tests/unit/test_observability_config.py`.
- **Result:** after 6 requests the panels say "no traffic"; during 2,680 requests p95 is
  35 ms. 0 query errors, promtool SUCCESS, 238 tests pass.
- **Slow first request:** caused by swap on the 2.8 GB Docker VM after 40 idle minutes
  (every stage slow, not one dependency). Not a code bug; no change made.

---

# Q: How do I take RiskStream from PaySim to real-world use?

**Context.** The model is trained on PaySim, which is simulated data. The system
around it is built the way a production system would be, but a real deployment
would need training on a company's own transactions and real business costs in
the decision policy. This project is for learning, so the question is: how would
this scale for real-world use, how do you keep improving the model and the data,
and how do you handle many more users efficiently?

**Short answer.** It is not one change but three separate tracks: get better
data, improve the model in a continuous loop, and scale the system. Real fraud
teams work on all three at once, and each one can be practised in this project.

## 1. The data problem

**Why PaySim limits you:** its fraud is too easy to catch. The ablation showed
it: with balance columns the model scored PR-AUC 0.9999, without them only 0.62.
That gap comes from the way the simulator was built, not from a real fraud
pattern. Real data is messier in ways PaySim doesn't have:

| Real data has | What it means |
|---|---|
| Rich signals | device, IP address, merchant, card, location, login behaviour |
| Late and noisy labels | a chargeback arrives weeks later; some fraud is never reported |
| Selection bias | a declined payment never gets a label, so you never learn whether that decline was right |
| Adaptive fraudsters | when you block one pattern, they switch to another |
| Privacy rules | card numbers and personal data need protection (PCI DSS, GDPR) |

**What you can do as a learner:**

| Dataset | Why use it |
|---|---|
| **IEEE-CIS Fraud Detection** (Kaggle, from Vesta) | Real anonymised e-commerce payments: about 590k transactions, about 3.5% fraud, hundreds of features (card, device, email domain). **Best next step**: the adapter layer was built so IEEE-CIS can plug in as a second dataset. |
| **Bank Account Fraud (BAF)** (Feedzai, NeurIPS 2022) | Realistic synthetic account-opening fraud, with versions that include bias, so you can study fairness |
| **Credit Card Fraud** (Kaggle, ULB) | 284,807 real card transactions with 492 frauds; features are anonymised by PCA, so there is little to engineer |

Training on IEEE-CIS would show that the pipeline isn't tied to PaySim, and the
results would be believable numbers, not 0.9999.

## 2. Improving the model continuously

At a company the model is never "finished". It runs in a loop (Phases 7 and 8):

```text
score ──► collect labels ──► measure real performance + drift ──► retrain
  ▲                                                                  │
  └──── canary ◄── shadow ◄── challenger must beat champion ◄────────┘
```

What matters most in practice:

1. **Measure on labelled outcomes, not on the training score.** Precision,
   recall and money saved, tracked over time.
2. **Fix the selection-bias gap.** Send a small, controlled share of would-be
   declines to review instead. That share then gets labels, so you learn whether
   the declines were right.
3. **Backtest by time.** A new model is compared with the current one on recent
   data it never saw: the same chronological-split rule already used here.
4. **Better features matter more than new algorithms.** For example:
   - device and IP velocity;
   - graph features, such as how many accounts share a device, or whether this
     receiver is connected to known fraud;
   - merchant risk.
5. **Use real costs.** Finance supplies the cost of a missed fraud, a wrong
   decline and an analyst review. The policy file already has this structure;
   only the numbers would change.
6. **Explain decisions.** Reason codes (for example from SHAP) tell analysts and
   regulators why a payment was declined.

## 3. Scaling to more users

**Rule one: measure before scaling.** Phase 9 (load testing) finds the real
limits. Today we only know that one API instance gives about 35 ms p95 at the
low rates tested; its maximum throughput is not known yet.

How each part scales once the limits are known:

| Part | How it scales | Why it's possible here |
|---|---|---|
| **API** | More copies behind a load balancer; autoscale on CPU or latency | It is stateless, and idempotency by `transaction_id` makes retries across copies safe |
| **Model** | Usually not the bottleneck: inference takes a few milliseconds | Bigger models can get their own inference service later |
| **PostgreSQL** | Connection pooler (PgBouncer); split the predictions table by month; read replicas for analysts; archive old data | Writes are the usual first bottleneck |
| **Redis** | Redis Cluster, splitting keys by account across nodes | Keys are already per account |
| **Kafka** | More partitions plus more consumer copies | Consumers run in parallel up to the partition count, currently 6 |
| **Operations** | SLOs such as "99.9% of requests under 100 ms", on-call rotation, cost tracking | The Phase 6 monitoring is the base for this |

Beyond that, very large systems run in several regions and put a separate fast
rules engine (for example for blocklists) in front of the model.

## 4. Suggested path for this project

| Step | What | What you get |
|---|---|---|
| 1 | **Phase 7** (labels, drift, retraining) on PaySim, with a simulated delay before labels arrive | You learn the improvement loop |
| 2 | **Add IEEE-CIS** as a second dataset through the existing adapter design, and retrain | Realistic results and richer feature work |
| 3 | **Phase 9 load test** (k6 or Locust) | Real numbers on how far one laptop setup goes and where it breaks |
| 4 | **Phase 10 on AWS**, only if you want cloud experience and only with explicit approval (it costs money) | Experience running managed services |

---

## 7. IEEE-CIS added as a second dataset (offline)

- **Phase:** between Phase 6 and Phase 7 (repeats Phases 1-2 for real data).
- **Before:** only PaySim (simulated). Its fraud is a simulator artifact, so test PR-AUC
  was 0.9999: an impressive-looking number that says nothing about real fraud.
- **Problem:** the pipeline had never been shown to work on real data, and the results
  were not believable.
- **Change:**
  - adapter, validation, EDA and day-based split for IEEE-CIS
    (`src/riskstream/data/adapters/ieee_cis.py`, `src/riskstream/data/ieee_cis.py`);
  - 449 features: source columns, de-duplicated V columns (281 of 339), category
    encodings learned from training rows only, and point-in-time behaviour per card1 and
    per client (uid) (`src/riskstream/features/ieee_cis.py`, `configs/ieee_cis_features.yaml`);
  - per-dataset model config (`configs/model_ieee_cis.yaml`); training, calibration,
    cost policy and model bundles reused unchanged;
  - CLI: `--dataset ieee_cis` for prepare-data, build-features, train, tune-policy;
  - docs: `docs/ieee_cis.md`, ADR 0011; 15 new tests.
- **Problems found on the way:**
  - the identity join reordered rows (Polars does not keep row order in joins by default),
    so validation reported 2,332 time-order violations; fixed with `maintain_order="left"`,
    with a regression test;
  - 3 exact duplicate records in the source were quarantined.
- **Result:** test PR-AUC **0.530** (ROC-AUC 0.911) for the selected LightGBM; 61.8% of
  test fraud flagged while reviewing or declining 6.0% of payments. Full training run
  56 min, peak memory 2.5 GB, with Docker stopped.
- **Finding to act on:** without our card1 behaviour features, validation PR-AUC is
  *higher* (0.624 vs 0.595, same hyperparameters). They follow total traffic volume, which
  changes week to week. The next feature version should fix or drop them.
---

## 8. IEEE-CIS behaviour features fixed (feature version ieee-1.1.0)

- **Phase:** IEEE-CIS offline work, follow-up to entry 7.
- **Before (1.0.0):** 42 history features per card group (card1) and per client (uid).
  Removing them *raised* validation PR-AUC (0.624 vs 0.595).
- **Problem:** the features meant to describe past behaviour were making the model worse,
  and the first explanation (card1 counts follow traffic volume) was only a guess.
- **How it was investigated** (validation only; the test split was never read):
  1. a drift check (PSI, train vs validation) found 4 features that shift with elapsed
     time (e.g. `card1_txn_count_all`: median 219 in train, 695 in validation);
  2. removing those, capping "hours since last" at 30 days and dropping the first 30 days
     did **not** help (-0.005 and -0.012), so the volume explanation was wrong;
  3. testing each entity showed the **card1 features are the harmful part** (+0.013 when
     removed, 95% CI +0.009 to +0.018), with or without Vesta's V columns. card1 is a group
     of many clients, and patterns learned from groups did not hold in later weeks;
  4. new per-client "novelty" features (same email, device, browser as before?) were
     built and verified (0 mismatches in 2,100 values), but added nothing (+0.000).
- **Change:** card1 history features removed; uid history and novelty kept and measured;
  the feature set is now chosen on validation like a hyperparameter
  (`lightgbm` and `lightgbm_no_behavior` get the same 10 trials). Validation chose the
  model without our history features. Files: `configs/ieee_cis_features.yaml`,
  `configs/model_ieee_cis.yaml`, `src/riskstream/features/ieee_cis.py`,
  `scripts/ieee_behavior_experiment.py`, `reports/experiments/ieee_behavior_round{1,2,3}.md`.
- **Result:** test PR-AUC 0.530 -> **0.556**; fraud flagged on test 61.8% -> 65.7%;
  recall at 1% FPR 43.4% -> 47.8%. The test set has now been used twice (disclosed).
  256 tests pass (3 new).
- **Lesson:** Vesta's own columns (C counts, D time deltas, V) are already built from the
  full payment history we never see, so our history features had nothing to add here.
  They will matter in an online version, where those provider columns would not exist.
---

## 9. IEEE-CIS cost assumptions replaced (decision policy `ieee-1.0.0`)

- **Phase:** IEEE-CIS offline work, follow-up to entries 7 and 8.
- **Before:** the IEEE-CIS decision policy used PaySim's costs (decline 25 + 2% of amount, review
  5, review queue 2%). They were chosen for simulated mobile money.
- **Problem:** the costs decide the thresholds, so the policy rested on numbers with no basis for
  e-commerce. Scored under realistic costs, the old thresholds declined 4.4% of test payments and
  cost 377,224 USD against 277,479 USD for thresholds tuned to the new costs.
- **Change:**
  - `configs/thresholds_ieee_cis.yaml`: a per-dataset cost file. Every number is marked sourced,
    derived or assumed, with links (chargeback fees, retail margin, false-decline churn surveys,
    manual-review time). PaySim keeps its own costs (tested).
  - fraud approved = 1.0 x amount + 25; legitimate declined = 0.33 x amount + 20; review = 7;
    reviewers stop 95% (assumed, no figure found); review queue 3% (from a two-analyst staffing
    calculation on the measured 3,245 payments per day).
  - 11 sensitivity scenarios, each re-optimized, including LexisNexis' 4.61 USD per 1 USD of fraud.
  - policy files and reports now store each cost's basis and each scenario's queue limit.
  - code: `thresholds_config(dataset)`, `CostMatrix.from_config(dataset=...)`, `tune_for_scores`
    accepts a per-scenario queue limit. Docs: ADR 0012 and `docs/ieee_cis.md`.
  - 10 new tests, including one that recomputes every derived number from its inputs.
- **Found on the way:** the threshold search (300 steps) was too coarse for 3.5% fraud: three
  scenarios collapsed onto the same thresholds. 1,200 steps cut validation cost 1.0%; 4,800 gained
  only 0.2% with unstable thresholds, so 1,200 was chosen on validation only.
- **Result (test, thresholds fixed on validation):** 63.0% of fraud reviewed or declined, 5.6% of
  payments reviewed or declined, 58.9% of fraud amount stopped, 50.0% cheaper than approving all.
- **What matters most:** the review queue limit. Fraud amount stopped is 53.5% at a 1% queue,
  63.4% at 3%, 72.2% at 6% and 77.5% at 10%. On test the queue is 3.7% against a 3% limit, so
  review volume must be monitored in production.
- **Limits:** the costs are published ranges and my assumptions, not a merchant's figures; the
  policy stays `unapproved`. The training report and bundle metadata still show the old
  PaySim-cost thresholds; the policy file is the one to use. 244 tests pass.
---

## 10. Review queue running over its limit: headroom, limit metric and alert

- **Phase:** 6 follow-up (monitoring), with a policy change for IEEE-CIS.
- **Before:** the policy planned the review queue exactly at its limit, and the live system had no
  check on queue size.
- **Problem:** on IEEE-CIS the queue used 2.96% of a 3% limit on validation and **3.73%** on test
  (24% over), because fixed score cutoffs do not hold the queue size when scores shift. Analysts
  would have faced reviews they could not clear, with nothing to say so.
- **How the size of the fix was found (validation only):** the daily review share has std 0.59% (twice
  random sampling noise, since fraud is bursty), its 95th-percentile day is 1.318x the mean, and it
  rose 19% between the two halves of validation. That gives 24.1% headroom, rounded up to 25%.
- **Change:**
  - `review_queue_headroom` in the cost config: thresholds are planned for limit x (1 - headroom)
    = 2.25% (IEEE-CIS policy `ieee-1.1.0`; PaySim unchanged).
  - the policy file's limit is exposed as `riskstream_review_queue_limit_ratio`; a policy without
    one removes the series (an unlabelled gauge could not be unset, which a test caught).
  - alert `ReviewQueueOverCapacity`: 24-hour share above the limit for 1 hour, at least 500
    decisions. Recording rules `riskstream:review_share:ratio24h` and `riskstream:decisions:increase24h`.
  - dashboard panel "Review queue vs limit (24 h share)"; runbook section; ADR 0013.
  - 5 promtool cases. Mutating the rule (dropping the volume guard, `for: 1h`, a default limit,
    the 24 h window, or lowering the threshold) fails the tests each time. The first version of the
    `for: 1h` test did not catch its mutation (it ran before the volume guard was met); fixed.
- **Result (IEEE-CIS test, thresholds fixed on validation):** queue **2.79%** against the 3% limit
  (was 3.73%). Price: 60.8% of fraud reviewed or declined (was 63.0%), cost reduction 46.0% (was
  50.0%). Live check: 29 rules healthy, the PaySim policy's 2% limit shows in Prometheus, 2,830
  real decisions give a 0.037% review share, and the alert expression is true or silent as expected
  against hypothetical limits. 275 tests pass with the live services running (0 skipped).
- **Limits:** the headroom allows a 1.33x rise in queue size; the validation-to-test rise was 1.26x,
  so about 6% margin remained. A bigger shift still overfills the queue and the alert reports it.
  Cutoffs that adapt to the queue are Phase 7 (they would approve more fraud during a fraud
  spike, a trade-off to evaluate first). The cost matrix does not price an overfull queue.
---

## 11. Phase 7 decisions and the package compatibility check

- **Phase:** 7 (preparation; no Phase 7 code yet).
- **Decisions made:**
  - **Prefect: no server.** Flows run locally. Retraining on IEEE-CIS peaks at about 2.5 GB and needs Docker
    stopped, so a server container would be down exactly when the flow runs; with the full stack up only about
    0.7 GB is free. Lost: built-in schedules, UI, event triggers (Windows Task Scheduler or a manual command
    replace schedules; a server can be started on the host for a demo).
  - **Label delay: random**, seeded, scaled to each dataset (PaySim hours, IEEE-CIS days). A fixed delay makes the
    maturity rule trivially correct, so it is used only as a unit-test fixture. PaySim spans only 743 hours, so
    day-scale delays would leave almost nothing matured there.
- **Compatibility check** (`pip install --dry-run --only-binary=:all:`, Python 3.14.3, nothing installed):
  Prefect 3.9.6 and Evidently 0.7.23 both resolve from wheels and together without conflicts (87 new packages).
  The one change to an installed package is **redis 8.1.0 to 8.2.0**, the library the online store uses.
- **Found on the way:** pip would have picked `wrapt 2.6.0.dev1`, a development build, through
  evidently -> statsmodels -> formulaic. `requirements.txt` caps it below 2.6 (stable 2.5.2 has a 3.14 wheel).
- **Change:** `requirements.txt` now lists `prefect>=3.9,<4`, `evidently>=0.7.23,<0.8`, `wrapt>=2.5,<2.6`;
  Phase 7 in `Phases.md` records the decisions. **You install the packages** (the project rule).
- **After installing:** regenerate `requirements-lock.txt` and rerun the full suite, including the Redis
  integration tests, because of the redis upgrade. The container image is built from the lock file and is not
  affected until the lock changes.
- **Limits:** the dry run proves the packages can be resolved and have Windows wheels for 3.14. It does not
  prove they run correctly on 3.14; that is tested when Phase 7 code uses them. Evidently's API changed between
  minor versions, so it is pinned below 0.8; if it misbehaves, drift falls back to our own PSI and KS checks.
---

## 12. Phase 7 part 1: delayed labels, the install check, and the lock files

- **Phase:** 7 (part 1 of 5).
- **Before:** the labels table and `POST /v1/labels` existed (Phase 3), but nothing produced labels, so
  performance could not be measured. The new packages were listed but not yet installed.
- **Install check (after you installed Prefect and Evidently):**
  - Prefect works without a server on Python 3.14 (retries and failure states verified).
  - **Evidently 0.7.23 installs but does not import** on pandas 3.1.1: it needs a private pandas function that pandas
    removed, used only by a legacy column-type test. With a one-function shim it works and is correct (45 of 45
    shifted columns flagged), but it costs 96 s and about 1 GB for 5,000 rows of 442 features. **Recommendation:** our
    own PSI/KS engine for numbers and alerts, Evidently only for the HTML report on a sample behind an isolated
    compatibility module, cross-checked against each other. Pinning pandas below 3 was rejected.
  - `redis` went 8.1.0 to 8.2.0: all tests passed, including the Redis integration tests.
- **Problem found:** adding Prefect and Evidently to the single lock file would put about 95 packages into every
  Docker image, although flows and reports run on the host. **Change:** two locks, generated by
  `scripts/update_locks.py`: `requirements-lock.txt` (111 runtime packages, what the image installs) and
  `requirements-full-lock.txt` (206, the host). The method was validated by recomputing the runtime lock from
  `requirements.txt` alone and matching the lock in git on all 111 packages.
- **Change (labels):** `configs/labels.yaml`, `src/riskstream/labels/process.py` (pure plan) and `sender.py`, the
  command `send-labels` (`--dry-run`, `--as-of-step`), `LABELER_API_KEY` and a dedicated `label-sender` key that can
  only label. ADR 0014 records the reasoning.
- **How labels work:** the outcome comes from the dataset, but what the system sees depends on its decision: approved
  fraud returns as a chargeback after a random delay, reviews are resolved by an analyst (95% of fraud caught, the
  cost policy's own rate), declined payments are never labelled (selection bias), and legitimate approvals are never
  labelled. `label_time` is the simulated "known at" time; the server's `available_at` means nothing in a simulation.
- **Result (live, 27,309 scored PaySim payments):** 37 labels created, a resend created 0 (37 replayed), advancing the
  simulated clock created the 2 late ones, no duplicates, and the key cannot score or read (403).
- **Finding:** the live model declined exactly the 268 fraud payments in those steps, so PaySim has no chargebacks
  and only 39 analyst labels. Performance, drift and retraining results must come from IEEE-CIS.
- **Caught on the way:** my first draft of two tests contained assertions that could never fail (`or True`, and
  `x == 0 + x`); both were replaced with real checks. A test also had wrong arithmetic (10x is not "more than 10x").
- **State of the stack:** Docker had been restarted, so the relay, consumer, worker, MLflow and monitoring
  containers are stopped and Redis is empty. Part 1 only needed PostgreSQL and the API. The 39 label events wait in
  the outbox and publish when the relay starts. 327 tests pass.
---

## 13. Decision: no AWS deployment (cloud-ready, not cloud-deployed)

- **Phase:** 10 and 11 (plan change; no code yet), with a demo note in `Phases.md` Part D.
- **Decision (you):** do not deploy to AWS because of the cost. No AWS account, credentials or resources are used.
- **Before:** Phase 10 planned a Terraform deployment after your approval; Phase 11 planned CI/CD that deploys to
  staging and production.
- **Change (docs only):**
  - **Phase 10** is now "cloud-ready, not cloud-deployed": Terraform checked with `terraform init -backend=false`
    and `terraform validate` (no credentials needed), a cost estimate, an architecture diagram, and a deploy/destroy
    runbook. `terraform apply` is never run. `terraform plan` needs credentials, so it is out of scope.
  - **Phase 11** runs CI on GitHub Actions without AWS (lint, tests, promtool, dashboards, image build, scan,
    `terraform validate`). The deploy job is written but manual (`workflow_dispatch`) and disabled.
  - **Demo options** (`Phases.md` D1b, README roadmap): recorded walkthrough of the scripted local demo; README with
    screenshots and measured numbers; optional local Ops console after Phase 8; optional time-boxed VPS or Docker
    Compose demo.
- **Limits, stated plainly:** there is no proof of a managed-cloud run. Valid Terraform can still fail at apply time
  (permissions, quotas, sizes). The disabled deploy job is never exercised, so it is unproven. Capacity and latency
  numbers come from one laptop with 5.9 GB of RAM and do not predict cloud capacity.
- **Files changed:** `Phases.md`, `README.md`, `notes.md`. Nothing committed; no code or tests touched.

---

## 14. Phase 7 part 2: real performance tracking on matured labels
- **Phase:** 7 (part 2 of 5).
- **Before:** labels existed (part 1), but nothing turned them into precision, recall or cost. A naive count would
  treat a payment scored yesterday as legitimate (its chargeback has not arrived) and would miss every declined fraud
  payment (never labelled).
- **Change:** `src/riskstream/monitoring/performance.py` (pure analytics), `performance_sources.py` (IEEE-CIS offline
  or the live database), `performance_metrics.py` (gauges), the command `monitor-performance`, a "Labelled
  performance" row on the Model Serving dashboard, a `performance-monitor` scrape job with a new `tier: batch`, and
  `check_dashboards.py` showing a down batch target as IDLE. ADR 0015 records the design.
- **Rules:** a payment is matured when `event_time + longest chargeback delay <= as_of` (IEEE-CIS 720 h); unmatured
  payments are excluded from every number. A label is known only by `label_time`. The observed view (APPROVE and
  REVIEW, known fraud labels) is shown beside the oracle (dataset truth, all payments); the difference is the
  selection bias. Weeks with fewer than 200 matured payments show counts only (fixed before any run).
- **Result (IEEE-CIS, model `20261124083727-ieee_cis-lightgbm_no_behavior`, policy `ieee-1.1.0`, val + test, 172,979
  payments, 92 s, 986 MB peak):** 87,549 matured, 85,430 excluded. REVIEW precision 25.4% observed and oracle. Recall
  of REVIEW 31.1% observed against 16.6% oracle; recall of REVIEW + DECLINE 63.3% (not observable from labels). Cost
  per matured payment 2.590 observed against 2.905 oracle; the 27,563 difference is exactly the wrongly declined
  legitimate payments. Review share 2.51% against a 3% limit. With `--maturity-hours 240` the test weeks of June 4 to
  June 18 become measurable (oracle REVIEW precision 18.2%, 18.6%, 22.4%), and about 6,211 of the cost bias is fraud
  whose chargeback had not arrived: the late-label bias.
- **Finding:** the observed recall (31%) is almost twice the like-for-like true recall (17%), because declined fraud
  is missing from its denominator. Precision has no such bias here because analysts label REVIEW payments in both
  directions.
- **Limits:** every label is simulated, so this shows the mechanism, not real performance. The validation weeks are
  the period the thresholds were tuned on (optimistic). With a 30-day maturity the newest month cannot be judged.
  The test split was scored only to report; nothing was tuned on it. PaySim was not run (database unreachable); its
  part 1 result stands: it has almost no fraud labels because the live model declined every fraud payment.
- **Not done on purpose:** no Prometheus alert. Gauges come from an on-demand host command, so a stale value would
  drive the alert, and promtool needs Docker (not running). The dashboard check against a live Prometheus was not run.
- **Tests:** 29 new (20 analytics, 4 sources and parser, 3 live-database input, 2 dashboard and scrape config). Full
  run with services stopped: 334 passed, 22 skipped (356 tests). The earlier 327 passed with services up. Ruff clean.
- **Files changed:** `src/riskstream/monitoring/performance*.py`, `src/riskstream/cli.py`,
  `scripts/build_dashboards.py`, `scripts/check_dashboards.py`, the Model Serving dashboard JSON,
  `infrastructure/prometheus/prometheus.yml`, three new test files, `tests/unit/test_observability_config.py`,
  `docs/decisions/0015-performance-on-matured-labels.md`, `docs/monitoring.md`, `Phases.md`, `README.md`, `notes.md`.
  Nothing committed.

## 15. Phase 7 part 3: drift monitoring

- **Phase:** 7, part 3 of 5.
- **Before:** nothing compared recent traffic with the training data. Part 2 measured performance, but labels arrive
  weeks late, so a model could go wrong a month before performance showed it.
- **Change:** `src/riskstream/monitoring/drift.py` (PSI, KS, score drift, decision mix, fraud rate, Markdown report),
  `drift_sources.py` (reference sample, baseline window, weekly windows), `drift_metrics.py` (gauges), the command
  `drift-report`, a "Data and score drift" row on the Model Serving dashboard, a `drift-monitor` scrape job
  (`tier: batch`, port 9105), alerts `FeatureDriftWidespread` and `ScoreDistributionDrift` with a freshness guard,
  runbook sections, and ADR 0016.
- **Rules (fixed before the first real run):** drifted at PSI >= 0.25; alerts at >= 10% of features drifted or score
  PSI >= 0.25; windows under 500 rows are not evaluated; features are compared with a 50,000-row training sample, the
  score with a baseline window (the first 14 days after training), because a model scores its own training data
  differently from new data.
- **Result (IEEE-CIS, model `20261124083727-ieee_cis-lightgbm_no_behavior`, 407 features, val + test, 96 s, 1.46 GB
  peak):** the control (two halves of the training sample) flagged 0 of 407 features (largest PSI 0.0015). The real
  weekly windows flagged 4 to 19 of 407 features (1.0% to 4.7%), score PSI 0.001 to 0.026 (stable), REVIEW share up
  0.15 to 1.11 points over the baseline. No window reached the 10% alert level.
- **Injected drift (real window days 142-148):** +1 SD added to 60 randomly chosen continuous columns. The drifted
  share rose from 4.7% to 12.8% (above the alert level) and 34 of the 60 injected columns were flagged. The other 26
  are skewed columns where 1 SD is mostly outlier spread, so the bulk of the distribution barely moved.
- **Finding:** the largest PSI values in the last windows come from a change in how often fields are missing (the `V`
  and `M` columns, with KS below 0.04) and from `day_of_week` in a partial final week, not from shifted values. The
  runbook tells the operator to check the source first. The fraud rate was lower than the training rate in two weeks
  (z -3.9, -3.6), higher in the last (z 2.0).
- **Limits:** the data is one simulated period, so these are mechanism checks. Fraud rate uses dataset truth. The
  evidence is not about a real attack. The Evidently HTML report was not built (own report only; ADR 0016).
  The live dashboard check against Prometheus was not run.
- **Tests:** 16 new unit tests (known PSI value, shifts flagged, clean not flagged, edge cases, gauges, report), 2
  new config tests, 4 new promtool cases (fires, below threshold, stale run silent, score drift). Full run with live
  services: 374 passed. Ruff clean.
- **Files changed:** `src/riskstream/monitoring/drift*.py`, `src/riskstream/cli.py`, `scripts/build_dashboards.py`, the
  Model Serving dashboard JSON, `infrastructure/prometheus/{alerts.yml,prometheus.yml,tests/alerts_test.yml}`,
  `tests/unit/{test_drift.py,test_observability_config.py}`, `docs/{incident_runbooks.md,monitoring.md}`,
  `docs/decisions/0016-drift-monitoring.md`, `Phases.md`, `README.md`, `notes.md`. Nothing committed.

## 16. Phase 7 part 4: retraining pipeline

- **Phase:** 7, part 4 of 5.
- **Before:** the monitors could say a model was going stale, but replacing it meant re-running `train` by hand on
  the original splits, which reads the test split and cannot tell matured from unmatured payments.
- **Change:** `src/riskstream/training/retrain.py` (plan a matured window, check it, fit, tune the policy, register,
  report), `src/riskstream/flows/retrain.py` (the Prefect flow, ephemeral, no server), `configs/retrain.yaml`, the
  command `run-flow retrain`, optional validation and test frames in `run_policy_tuning`, ADR 0017.
- **Rules (fixed before the first real run):** only matured days are read (day d at time T when d + 1 + 30 <= T); the
  newest 30 matured days validate (calibration, thresholds, selection) and the earlier days fit (all fraud, the same 25%
  negative sample); fail if fit has under 1,000 or validation under 300 fraud cases, or if any later row was read; the
  original test split is not read; the bundle goes to `models/challengers/`, not `models/candidates/`; the policy is
  written unapproved with `"test": null`; MLflow version registered with the alias `challenger` only.
- **Result (IEEE-CIS, simulated day 182, `lightgbm_no_behavior`, 10 trials, about 17 min with Docker stopped):** fit
  days 0-121 (116,279 sampled rows, 14,785 fraud), validation days 122-151 (85,043 rows, 2,884 fraud), sigmoid
  calibration, validation PR-AUC 0.6197, ROC-AUC 0.9285, Brier 0.01903. Thresholds REVIEW 0.1590, DECLINE 0.5136.
  Registered as `riskstream-ieee_cis` version 1 with alias `challenger`; no `champion` alias exists.
- **Finding:** the champion's validation PR-AUC was 0.6238 on days 121-150, but both numbers come from their own tuning
  windows, so they do not rank the models. With 182 days of data and a 30-day maturity delay, a retrain at the end of
  the data fits days 0-121 and validates on 122-151, almost the champion's own data. The flow works; the result is a
  near-twin. A materially different model needs more history than this dataset has.
- **Limits:** labels are the dataset's truth for matured payments (a production retrain sees only observed labels;
  the feedback loop is not handled). Features and encoders are reused, not refitted. One real run only. The flow
  needs a reachable MLflow store (`--mlflow-uri` with the local sqlite file when the container is stopped). Windows
  prints a harmless connection-reset error when the temporary Prefect server stops.
- **Tests:** 12 new (window arithmetic 5, data selection 5, full flow on a tiny dataset 1, real Prefect flow stops at its
  first failed step 1). Full run with live services: 386 passed. Ruff clean.
- **Files changed:** `src/riskstream/training/{retrain.py,policy.py}`, `src/riskstream/flows/`, `src/riskstream/cli.py`,
  `configs/retrain.yaml`, `tests/model/test_retrain.py`, `docs/decisions/0017-retraining-flow.md`, `Phases.md`,
  `README.md`, `notes.md`. Nothing committed. Docker was stopped for the run and restarted (postgres, redis, redpanda,
  api); relay, consumers, MLflow, Prometheus and Grafana are stopped.

## 17. Phase 7 part 5: champion/challenger and promotion

- **Phase:** 7, part 5 of 5 (Phase 7 is complete).
- **Before:** part 4 left a registered, unapproved challenger and nothing that said whether it should replace the champion.
- **Change:** `src/riskstream/training/compare.py`, `configs/promotion.yaml` (the rule, written before the first comparison),
  commands `register-champion`, `compare-models`, `promote-model`, ADR 0018. `retrain.register_challenger` also tags
  the version with `model_version`.
- **Rule:** six gates, all required, a tie fails: cost at least 1% lower; one-sided 95% lower bound of the saving above
  zero (paired day-block bootstrap, 2,000 resamples, seed fixed); challenger REVIEW share within its policy limit; ECE at
  most 0.01 and at most 0.002 worse than the champion's; PR-AUC drop at most 0.005; same feature version. Window needs at
  least 14 days and 300 fraud cases. Both models run on matured days after both validation windows, each with its own
  policy, costs from the dataset truth (a simulation oracle).
- **Promotion:** needs `--approved-by`, a passed evaluation against the CURRENT registered champion, and a registered
  challenger. It moves the MLflow aliases (`champion`, `previous-champion`), removes `challenger`, writes an approved copy
  of the policy (the original stays unapproved), an audit event and `models/promotions/*.json`. It does not change what
  the API serves.
- **Real result** (days 152-181, simulated clock day 212, 85,429 payments, 2,994 fraud; evaluation 1): champion cost
  285,780, challenger 292,012 (2.2% worse); PR-AUC 0.5534 vs 0.5513; ECE 0.00450 vs 0.00511; challenger review share
  2.93% of 3%. Lower bound of the saving -15,074; the challenger was cheaper in 9.7% of resamples. Failed the two cost
  gates, passed the other four. **Rejected.** `promote-model` was run and refused ("Evaluation 1 did not pass").
  Registry: version 1 = challenger (alias removed only on promotion, so still `challenger`), version 2 = baseline
  champion with alias `champion`.
- **Finding:** retraining on almost the same data does not help, and the rule says so. The champion's PR-AUC on its
  own test split read 0.556; days 152-181 give 0.5534 (day 151 left out, no other change).
- **Limits:** one comparison on one simulated period; costs use truth that production does not have (shadow mode,
  Phase 8, is how a real comparison gets labels); the promotion path (a better challenger is promoted) is covered
  by tests, not by a real promotion; the champion's test split was read before (ADR 0011), the challenger never saw it.
- **Tests:** 24 new. Two deliberate mutations (skip the passed check, loosen a boundary) were caught. Full run with
  live services: 410 passed. Ruff clean.
- **Files changed:** `src/riskstream/training/{compare.py,retrain.py}`, `src/riskstream/cli.py`, `configs/promotion.yaml`,
  `tests/model/test_compare.py`, `docs/decisions/0018-champion-challenger-promotion.md`, `Phases.md`, `README.md`,
  `notes.md`. Nothing committed. Stack: postgres, redis, redpanda, api running; the rest stopped.


# Phase 8.5.7 — Interactive Policy Simulation ✅

**Completed and fully tested.**

This is one of the most important differentiating features of RiskStream for your capstone. Reviewers can now change decision thresholds and operational assumptions and immediately observe their consequences across an entire transaction population.

## 1. New Policy Lab interface

Here is the actual interface captured during browser testing using your IEEE-CIS model and validation cohort.

The transaction investigation window now has three connected views.

- **Lifecycle** — How was the transaction processed?
- **Explain decision** — Why did the model generate this prediction?
- **Policy lab** — What would happen if the decision rules changed?

## 2. Everything implemented

|Feature|Status|
|---|---|
|Interactive review threshold slider|✅|
|Interactive decline threshold slider|✅|
|Custom threshold input|✅|
|Individual transaction simulation|✅|
|Entire cohort simulation|✅|
|Original versus proposed policy comparison|✅|
|Financial cost estimation|✅|
|Analyst capacity simulation|✅|
|Adjustable manual review cost|✅|
|Review queue overload warning|✅|
|Decision transition matrix|✅|
|One-click simulation presets|✅|
|Restore original policy|✅|
|Invalid threshold handling|✅|
|Historical decision preservation|✅|
|Desktop and mobile layouts|✅|

---

# 3. Actual simulation results

I tested the simulator using the first **1,024 IEEE-CIS validation transactions**, processed through your actual model.

### Original policy

|Parameter|Original value|
|---|--:|
|Review threshold|14.72%|
|Decline threshold|43.95%|
|Approved transactions|967|
|Reviewed transactions|24|
|Declined transactions|33|
|Review workload|2.34%|
|Maximum review capacity|3%|
|Estimated total cost|$2,616.72|

Now comes the interesting part.

## 4. What happens when reviewers change the thresholds?

I independently verified all nine threshold combinations specified in your project roadmap.

The decline threshold remains at its original 43.95% throughout this experiment.

|Review threshold|Transactions requiring review|Capacity|
|---|--:|---|
|5%|100|🔴 Exceeded|
|10%|52|🔴 Exceeded|
|**14.72% — Original**|**24**|🟡 Within limit, above plan|
|20%|11|🟢 Within limit|
|25%|5|🟢 Within limit|
|30%|4|🟢 Within limit|
|35%|2|🟢 Within limit|
|40%|0|🟢 Within limit|
|43%|0|🟢 Within limit|

**All nine results matched the expected reference values.**

These figures were calculated from the stored predictions. They are not hardcoded into the frontend.

---

# 5. Demonstrating three different decisions for the same transaction

Remember your demonstration payment?

|Property|Value|
|---|---|
|Transaction ID|`ieee_3405305`|
|Amount|134.95|
|Fraud probability|37.86%|
|Original decision|REVIEW|

You can now produce three different simulated decisions without changing the transaction or retraining the model.

### Scenario A — Original policy

```
Review threshold       14.72%
Decline threshold      43.95%
Fraud probability      37.86%

Decision               🟡 REVIEW
```

### Scenario B — More permissive policy

```
Review threshold       40.00%
Decline threshold      43.95%
Fraud probability      37.86%

Decision               🟢 APPROVE
```

### Scenario C — More aggressive policy

```
Review threshold       10.00%
Decline threshold      30.00%
Fraud probability      37.86%

Decision               🔴 DECLINE
```

The fraud probability remains exactly the same in all three scenarios.

This demonstrates the architectural separation between **machine learning prediction and business decision-making**.

---

# 6. Financial impact simulation

I also implemented the financial consequences of alternative policies.

For example, reducing the review threshold from 14.72% to 10% produced the following actual simulation results.

|Metric|Original|Proposed|Change|
|---|--:|--:|--:|
|Approved|967|939|−28|
|Reviewed|24|52|+28|
|Declined|33|33|0|
|Review workload|2.34%|5.08%|+2.73 pp|
|Available review slots|30|30|0|
|Estimated cost|$2,616.72|$2,207.99|−$408.73|

At first glance, the proposed policy appears more economical.

However, there is an operational problem.

```
Available review slots      30
Required reviews            52
──────────────────────────────
Excess workload             22
```

The system automatically displays an **over-capacity warning**.

The projected $408.73 cost reduction assumes that all 52 reviews can be completed at the configured cost and effectiveness. It excludes additional staffing overhead and does not represent realized savings.

This creates an excellent discussion point during your presentation. A financially attractive policy may be operationally infeasible.

---

# 7. Analyst staffing simulation

I added an additional capability based on our previous discussion about the origin of the 3% review capacity.

Reviewers can change the number of available fraud analysts and calculate the resulting review capacity.

Using your project's assumptions:

- Eight working hours per analyst.
- Ten minutes per investigation.
- Approximately 3,245 daily transactions.

|Analysts|Daily review capacity|Approximate traffic capacity|
|--:|--:|--:|
|1|48|1.48%|
|2|96|2.96%|
|3|144|4.44%|
|4|192|5.92%|
|5|240|7.40%|
|10|480|14.79%|

You can also change the assumed cost per manual investigation.

The system recalculates the comparison using the same cost assumptions for both policies, allowing a fair comparison.

## 8. Decision transition matrix

The simulator shows exactly where transactions moved after changing the policy.

For the 10% review threshold simulation:

|Original ↓ / Proposed →|APPROVE|REVIEW|DECLINE|
|---|--:|--:|--:|
|APPROVE|939|**28**|0|
|REVIEW|0|24|0|
|DECLINE|0|0|33|

This tells reviewers that 28 previously approved transactions would now require manual investigation.

No existing transaction record is overwritten.

## 9. Simulation integrity

The Policy Lab includes several important safeguards.

- Original predictions remain unchanged.
- Original transaction decisions remain unchanged.
- Historical fraud labels remain unchanged.
- Model and policy versions are preserved.
- The simulation cannot deploy a policy.
- Reviewers cannot access another workspace's transactions.
- Future fraud outcomes remain hidden.
- Partial transaction cohorts are clearly identified.
- The comparison cohort stays fixed while controls are adjusted.
- Invalid threshold combinations are rejected.
- Unsupported amount-aware and mixed-policy cohorts are explicitly identified.

This phase supports IEEE-CIS threshold policies. PaySim continues through its independent transaction workflow.

---

# 10. Testing results

|Test suite|Result|
|---|--:|
|API, storage and streaming regression tests|**181 passed**|
|Console validation suite|**25 passed**|
|Full 1,024-payment broker replay|Passed|
|Nine reference threshold combinations|Passed|
|Approval, review and decline simulation|Passed|
|Financial calculation verification|Passed|
|Analyst capacity simulation|Passed|
|Invalid threshold handling|Passed|
|Original decision preservation|Passed|
|Clock and label preservation|Passed|
|Browser interaction testing|Passed|
|Mobile and desktop layout testing|Passed|
|Code quality checks|Passed|
|Launcher configuration verification|Passed|

The integration suite used PostgreSQL, Redpanda and your trained IEEE-CIS model. Browser testing used an isolated database populated with real validation predictions and an HTTP-scored demonstration payment.

# 11. How to demonstrate it yourself

Start the updated console.

```
venv\Scripts\python.exe -m scripts.run_console
```

Open [RiskStream Operations Console](http://127.0.0.1:8000/console).

### Step 1 — Prepare the transaction population

1. Pair your browser.
2. Open **Transaction simulator**.
3. Select **Batch**.
4. Click **Use demo cohort**.
5. Click **Start batch**.
6. Wait for all 1,024 transactions to be scored.

### Step 2 — Open the demonstration transaction

Search for:

```
ieee_3405305
```

Click **View lifecycle**.

### Step 3 — Demonstrate the complete journey

1. Show the transaction lifecycle.
2. Open **Explain decision**.
3. Explain the 37.86% fraud probability.
4. Open **Policy lab**.
5. Select the 40% preset and demonstrate APPROVE.
6. Select the 10% preset and demonstrate review queue overload.
7. Select **10% / 30%** and demonstrate DECLINE.
8. Increase analyst capacity.
9. Compare estimated financial costs.
10. Click **Restore original**.

You can perform this entire demonstration through the frontend without modifying code.

## 12. Documentation and implementation

- [Phase 8.5.7 documentation and presentation guide](C:/Users/Kaushik/Desktop/RiskStream/docs/phase_8_5_7.md)
- [Policy simulation engine](C:/Users/Kaushik/Desktop/RiskStream/src/riskstream/console/policy_lab.py)
- [Policy simulation tests](C:/Users/Kaushik/Desktop/RiskStream/tests/api/test_policy_lab.py)
- [Policy Lab screenshot](C:/Users/Kaushik/Desktop/RiskStream/docs/console/policy-lab.png)
- [Integration test evidence](C:/Users/Kaushik/Desktop/RiskStream/reports/phase_8_5_7/riskstream_validation_2299e494405849069b7d61ccb2d82deb/checks.xml)
- [Updated project roadmap](C:/Users/Kaushik/Desktop/RiskStream/Phases.md)

---

# Current Phase 8.5 progress

|Phase|Component|Status|
|---|---|---|
|8.5.1|Console architecture and prototype|✅ Complete|
|8.5.2|Live replay controls|✅ Complete|
|8.5.3|Operations Command Centre|✅ Complete|
|8.5.4|Interactive Transaction Simulator|✅ Complete|
|8.5.5|Transaction Lifecycle Visualization|✅ Complete|
|8.5.6|Explainable AI|✅ Complete|
|8.5.7|Interactive Policy Simulation|✅ Complete|
|8.5.8|Investigation and Case Management|Complete|
|8.5.9|Interactive Simulation Clock|Complete|
|8.5.10|Performance Monitoring|Complete|
|8.5.11|Drift Monitoring|Complete|
|8.5.12|Model Release and Governance|Complete|
|8.5.13|Guided Demonstration Mode|Complete|
|8.5.14|Complete Console Integration Testing|Complete|

# Phase 8.5.8 Investigation and Case Management (complete)

The analyst workflow now answers a question about the original policy.

**What happens after the system sends a transaction for manual review?**

Each committed IEEE-CIS REVIEW enters the scenario investigation queue.

```
Suspicious transaction
          ↓
     REVIEW decision
          ↓
    Investigation case
          ↓
    Analyst assignment
          ↓
   Evidence examination
          ↓
    Investigation notes
          ↓
    Analyst resolution
          ↓
      Audit history
```

A named analyst can claim a case, record evidence, release it for another analyst, resolve it or reopen it. Each change adds a revision to the audit history.

The 1,024-payment validation replay produced 24 review cases. Open the investigation queue and select ieee_3405305 to follow the [demonstration guide](docs/phase_8_5_8.md).

# Phase 8.5.9 Interactive Simulation Clock (complete)

Open Simulation clock from the payment or Open clock on the overview.
With validation offset 0 and 1,024 payments, watch ieee_3405305. Advance to
batch end, one hour, then two hours. Released outcomes rise from 7 to 8 to 9.
The selected payment first shows simulated fraud at the two-hour preset.
At 30 days, 32 outcomes are available. Unobserved payments remain unknown.

Time is absolute, saved per scenario and forward-only. Start a fresh replay
to repeat the demo. See the [presentation guide](docs/phase_8_5_9.md).

# Phase 8.5.10 Performance Monitoring (complete)

Open **Performance** beside **Open clock**, or **Cohort performance** from
a scored payment. After two hours the validation replay has nine observations
and no mature payments. At day 30 all 1,024 payments are mature, but only 32
outcomes have been released. Four of 24 reviews are fraud (16.67% precision).
Eight approvals are known fraud, so observed recall is 4/12 (33.33%).
The estimated subtotal of 1,212.82 units excludes unknown false decline costs.
See the [performance walkthrough](docs/phase_8_5_10.md).

# Phase 8.5.11 Drift Monitoring (complete)

Select **Drift** on the overview or inside Cohort performance. The first
and last 500 validation payments show 11 drifted features among 406 measured.
Score PSI remains stable at 0.0797. The decline share increases from 1.6%
to 4.8%. Investigate time of day and the score tail before drawing conclusions.
The offline retraining card reports a separate historical run. See the
[walkthrough and calculations](docs/phase_8_5_11.md).

# Phase 8.5.12 Model Release and Governance (complete)

Open Releases from the console to inspect dataset-wide deployment history.
Use Model evaluation for the rejected IEEE-CIS challenger and Isolated rehearsal
for the two test policies. Only the operator CLI can change rollout stages
in this workflow. See the [presentation guide](docs/phase_8_5_12.md).

# Phase 8.5.13 Guided Demonstration Mode (complete)

Use Guided demo for a fresh or prepared validation batch. Leave the clock
unset when preparing a blind run. The [presentation script](docs/phase_8_5_13.md)
covers the pinned trace, policy changes, delayed evidence and rollout review.
Open the [recorded fallback](docs/console/prototype.html) from disk for outages.

# Phase 8.5.14 Complete Console Integration Testing (complete)

The [validation guide](docs/phase_8_5_14.md) includes browser setup and
measurement scope. The event feed resumes from the last applied cursor.
Reduced motion also covers pipeline connectors. Phase 9 will need repeated
memory samples, concurrent viewers, reconnect bursts and scoring baselines.

# Phase 9.1 Environment preparation and resource assessment (in progress)

- **Before:** all Phase 7.5, 8 and 8.5 checks were rerun on 15 December 2026 and passed: full suite 482 passed
  (5 need a disposable database and were covered by the validations), lifecycle 58, release 13, console 60,
  promtool, dashboards, guide, ruff. Migration 0009 (head). No load tools installed; about 530 MB RAM free.
- **Change:** `requirements-load.txt` and the `[load]` extra (locust 2.48, psutil 7.2; dry-run showed 17 new
  packages and no upgrades), `configs/load.yaml` (levels, durations, stop rule, provisional SLOs, fixed
  correctness requirements, written before any measurement), `loadtest/environment.py` (machine, Docker and
  RiskStream snapshot), `loadtest/safety.py` (stop rule), `tests/unit/test_load_environment.py` (10 tests),
  `docs/phase_9.md`.
- **Waiting on:** the user installs `requirements-load.txt`; then the first environment snapshot is recorded.

# Phase 9.1–9.3 Environment, Locust framework and evidence collection (done)

- **9.1:** Locust 2.48.0 and psutil 7.2.2 installed by the user; `pip check` clean. First snapshot: 8 logical CPUs,
  6,020 MB RAM with 859 MB available, Docker VM 2,846 MB. Available RAM swings by hundreds of MB within minutes
  (Windows memory compression); the start check refused one run at 378 MB, as designed.
- **9.2:** `loadtest/` package: disposable stack (`riskstream_load_<tag>` database, run-only keys, API on port
  8100, Redis DB 14), a separate preparation process, PaySim and IEEE-CIS request bodies, Locust scorers, and
  `loadtest.run` for one experiment end to end. Console users are deferred to 9.7.
- **Problem found and fixed:** the first smoke kept about 300 MB of preparation memory (Polars, PaySim history)
  resident in the measuring process; the lowest available RAM was 267 MB. Preparation now runs in its own process
  that exits first; the measuring process stays near 85 MB and the lowest available RAM rose to 391–445 MB.
- **9.3:** per-second sampling of host RAM, pagefile, CPU and the API and Locust process trees, `docker stats`
  every 5 s, the stop rule, server-side percentiles from two Prometheus scrapes, and database correctness checks.
- **Finding:** on Windows the API's working set is trimmed under pressure (RSS 257 → 134 MB in a minute) while its
  private bytes rose 647 → 704 MB. Reports now record both; leak analysis uses private bytes. A PaySim-only API
  committing about 700 MB is relevant to the 768 MB container limit (checked in 9.11).
- **Smoke results (1 req/s, 60 s, not baselines):** 5 runs, 295 requests, all 201, 0 lost, 0 duplicate, one
  outbox event per decision, 0 safety stops, every load database dropped. PaySim client p95 82–110 ms across three
  identical runs, around the 100 ms target; IEEE-CIS p95 68–100 ms against 250 ms.
- **Tests:** 24 unit tests in `tests/unit/test_load_environment.py` and `test_load_monitor.py`. Ruff clean.

# Phase 9.4 Baseline API performance (in progress)

- **Problem found (load generator):** the first six 5-minute baselines (5 users × 1 req/s) gave PaySim p50 83 ms
  and IEEE-CIS p50 70 ms, double the 1-user smoke runs. Cause: Locust constant throughput with all users spawned
  together keeps them in lockstep, so 5 requests arrived together each second (79.8% of gaps under 10 ms; each
  request saw 0–4 others in flight in equal shares). Fixed: `--arrivals poisson` (default), an absolute
  exponential schedule per user; reports now record measured arrival gaps and in-flight counts. The six runs are
  kept in `reports/phase_9/9_4_baseline/superseded_lockstep/`. A first Poisson version that waited after the
  response reached only 4.55 req/s and was replaced (`superseded_poisson_gap/`).
- **Probe:** PostgreSQL insert+commit from the host 6.6 ms p50 with one writer; about 950 commits/s with 16
  writers (`fsync` and `synchronous_commit` on). Not the limit at 5 req/s.
- **Stage breakdown (PaySim, evenly spaced 5 req/s):** server p50 34 ms, of which about 30 ms is database
  (idempotency lookup 6, history query 11, persist 12); model inference 1.6 ms. The IEEE route spends about 10 ms
  in features and model; the rest of its ~30 ms is database.
- **Observation for 9.14 (not changed):** the PaySim LightGBM booster keeps `num_threads=6` from training;
  `model_loader` only resets scikit-learn `n_jobs`, so each prediction can start 6 OpenMP threads. Under bursts
  inference rose from 1.6 to 6.4 ms.
- **Problem found (machine):** a browser started during an IEEE run; pagefile grew 577 MB and the safety rule
  stopped the run after 533 requests (p99 1.3 s; 0 lost, 0 duplicate). Kept in `invalid_interference/`.
- **Result (done):** six valid 5-minute runs at 5 req/s with independent arrivals, machine quiet. PaySim pooled
  p50/p95/p99 38.5/78.8/194.4 ms (4,403 requests); IEEE-CIS 34.7/68.4/147.7 ms (4,485). Both meet the provisional
  p95 (100 / 250 ms), p99 (500 ms) and success (99%) targets in every run. 8,888 decisions acknowledged, stored
  and in the outbox; 0 lost, 0 duplicate, 0 failures, 0 safety stops. Run-to-run p95 spread 65–99 ms and 48–92 ms.
  First minute slower (PaySim p95 148 vs 68 ms after it), so later parts use the 2-minute warm-up. One 1.2 s
  stall in PaySim r3 coincided with 234 MB of pagefile growth. `loadtest/summarize.py` writes the part summary.

# Phase 9.5 Progressive load (in progress, blocked by host paging)

- **Built:** loadtest/ladder.py (one API and database per ladder, Locust per level, 120 s warm-up excluded,
  600 s measured, gauges every 5 s, stability rule from configs/load.yaml), body reuse with unique ids,
  per-key limit of 10,000 req/s for the load scorer key (production 200 req/s per key is a client fairness rule).
  Trial at 5 and 10 req/s passed (722/722, p95 55 and 59 ms, 0 lost, 0 duplicate).
- **Problem 1:** the first full PaySim ladder stopped at 10 req/s on pagefile growth (531 MB, limit 512) and
  the kill lost Locust's unflushed request log (3,336 stored decisions, 0 logged). Fixed: line-buffered log;
  stop rule now uses hard page-ins (typeperf Pages Input/sec, 1,000/s averaged over 10 s); pagefile growth
  kept as a 1,536 MB backstop (original 512 recorded). Changed before any valid 9.5 data.
- **Problem 2 (open):** a 10 req/s trial then stopped on real paging (1,032 pages/s over 10 s, peak 2,748;
  idle 0-30). About 12.7 GB committed on 6 GB RAM. Not RiskStream: Docker WSL VM ~2,940 MB committed for
  ~400 MB of containers, Oracle Database XE service ~750 MB. Waiting for the user to free memory.

- **Oracle XE stopped by the user.** Short page-in bursts remained (up to 11,785/s for 3 s at idle), so the
  page-in rule became 1,000/s over 60 s or 5,000/s over 10 s (original 10 s recorded). Early-stopped levels
  are now measured over the part that ran.
- **PaySim ladder:** stable at 10 and 25 req/s (p95 54 and 84 ms); 50 req/s served everything (99.98%,
  50.2 req/s) but p95 421 ms. API process at 118% of one core: the single Python process is the limit.
  13 client-side connection errors (HTTP 0, never reached the app) to explain in 9.14. 60,973 decisions,
  0 lost, 0 duplicate.
- **IEEE-CIS ladder:** stable at 10 and 25 (p95 58 and 73 ms); 50 req/s stopped after 152 s by sustained
  paging (p95 254 ms vs 250, inconclusive). 38,567 stored, 12 committed without a client ack (in flight at
  the stop), 0 lost, 0 duplicate.
- **Cause of the paging:** Docker VM 2,846 MB with 1,885 MB Linux file cache, of which Windows keeps ~370 MB
  in RAM; PostgreSQL's growing files are paged back in. Proposed: .wslconfig memory cap + autoMemoryReclaim.

# Phase 9.6 Streaming pipeline throughput and consumer lag

[Runbook and limitations](docs/phase_9_6.md) and [evidence](reports/phase_9/9_6_streaming/summary.md).
Five completed one-minute experiments matched 4,200 IDs through downstream
delivery. One PaySim experiment hit the paging guard. The repeat passed.
The 10-second IEEE-CIS startup hold produced 107 events of peak lag and
the first zero after that peak at 19.16 seconds. Phase 9.7 is next.
The 9.5 ladder now excludes partial windows from both capacity boundaries.

## Phase 9.7 Console concurrency and browser performance

[Results and reproduction](docs/phase_9_7.md). Two bursts through 10 viewers met the route targets. 16 streams admitted at 20 and 50. Three guided cycles with two additional viewers measured 294 ms event-to-screen p95. Next is 9.8 stress and spike testing.

## Phase 9.8 Stress and spike testing

[Diagnostic and limitations](docs/phase_9_8.md). At 100 scheduled PaySim requests/s for 60 seconds, 3,143 succeeded, 2,856 returned HTTP 503 and one connection failed. Both recovery minutes passed. Three full runs stopped before overload due to host paging. Keep the full profile outstanding.

## Phase 9.9 Infrastructure failure injection and recovery

[Evidence and reproduction](docs/phase_9_9.md). Worker restart initially took 30.140 s. Lowered the shared consumer session timeout to 20 s. Two replacement-process runs drained eight records in 20.653 and 20.605 s. In each, 13 committed payments matched 13 events applied once after relay replay. Edge recovered 60 missing checkpoints in 1.354 s. Next is Phase 9.10.

## Phase 9.10 Model serving and rollout overhead

[Matched IEEE-CIS measurements](docs/phase_9_10.md). The actual challenger remained shadow-only. Full policy canary routing added 9.33 and 11.62 ms at the paired median. Automatic rollback preserved previous canary results. All 2,804 creations reconciled. Next is Phase 9.11.
