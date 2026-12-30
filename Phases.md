# RiskStream: phase by phase

This file explains the whole project in one place: what RiskStream is, what each phase built (or
will build), how the phases connect, what each phase hands to the next, and how to demonstrate each
one with an example. It ends with one full example of the finished system.

**How to read it.**

- Phases **0 to 6** and the **interlude** are complete and verified. Everything stated there was checked
  against the repository, the tests, or a measured run. Numbers come from the reports, not from memory.
- Phases **7 to 11** are planned. Their scope follows the roadmap and what the earlier phases already
  prepared in the code and database. Their example workflows are marked *illustrative*: those commands
  do not exist yet and may change. The exact scope of each phase is confirmed with you before it starts.
- Every phase section uses the same headings, so you can jump to the same part in any phase.

## Contents

- [Part A: The project at a glance](#part-a-the-project-at-a-glance)
  - [What RiskStream is](#what-riskstream-is)
  - [How the whole system works](#how-the-whole-system-works)
  - [Key ideas in plain language](#key-ideas-in-plain-language)
  - [Status of every phase](#status-of-every-phase)
  - [How the phases hand over to each other](#how-the-phases-hand-over-to-each-other)
  - [Ground rules](#ground-rules)
- [Part B: Completed phases](#part-b-completed-phases)
  - [Phase 0: Workspace inspection and plan](#phase-0-workspace-inspection-and-plan)
  - [Phase 1: Data foundation](#phase-1-data-foundation)
  - [Phase 2: Features, models and decision policy](#phase-2-features-models-and-decision-policy)
  - [Phase 3: The scoring service](#phase-3-the-scoring-service)
  - [Phase 4: Streaming and online features](#phase-4-streaming-and-online-features)
  - [Phase 5: Containers and the local environment](#phase-5-containers-and-the-local-environment)
  - [Phase 6: Monitoring and alerting](#phase-6-monitoring-and-alerting)
  - [Interlude: the second dataset, costs and queue capacity](#interlude-the-second-dataset-costs-and-queue-capacity)
- [Part C: Planned phases](#part-c-planned-phases)
  - [Phase 7: Learning from outcomes](#phase-7-learning-from-outcomes)
  - [Phase 8: Safe model rollout](#phase-8-safe-model-rollout)
  - [Phase 8.5: Interactive RiskStream Operations Console](#phase-85-interactive-riskstream-operations-console)
  - [Phase 9: Load, scale and failure testing](#phase-9-load-scale-and-failure-testing)
  - [Phase 10: Cloud-ready Terraform, not deployed](#phase-10-cloud-ready-terraform-not-deployed)
  - [Phase 11: CI/CD on GitHub Actions and hardening](#phase-11-cicd-on-github-actions-and-hardening)
- [Part D: The finished project, end to end](#part-d-the-finished-project-end-to-end)
- [Appendix: where things are](#appendix-where-things-are)

---

# Part A: The project at a glance

## What RiskStream is

RiskStream is a **fraud detection and decisioning platform** built with traditional machine learning
(gradient-boosted trees, no deep learning). A payment system sends each payment to RiskStream *before*
completing it. RiskStream answers in about 40 milliseconds with one of three decisions:

| Decision | Meaning |
|---|---|
| **APPROVE** | the payment goes through |
| **REVIEW** | the payment is held for a human analyst |
| **DECLINE** | the payment is blocked |

Around that answer sits everything a production system needs: a database that records every decision,
a streaming pipeline that keeps account history fresh, monitoring and alerts, containers, and (in the
phases still to come) a loop that learns from outcomes, a safe way to replace the model, load testing,
a cloud deployment and an automated delivery pipeline.

**It is a learning and portfolio project.** The engineering around the model is built the way a
production system would be. The data is not production data:

| Dataset | Used for | Honest limit |
|---|---|---|
| **PaySim** (simulated mobile money, 6.36M rows) | the live system: API, streaming, Redis, monitoring | its fraud is a simulator artifact, so scores near 1.0 say nothing about real fraud |
| **IEEE-CIS** (real, anonymized e-commerce cards, 590k rows) | offline modelling with realistic numbers | not served through the API; costs are assumptions |
| Credit Card (ULB) and BAF (bank account opening) | downloaded, **not used yet**; possible benchmark and fairness study | a different problem or no account ids |

No result in this project describes real-world fraud performance, and the documents say so wherever a
number appears.

## How the whole system works

```mermaid
flowchart LR
    subgraph offline["Offline: build a model (Phases 1-2, interlude)"]
        D[Raw data] --> V[Validate, split by time]
        V --> F[Point-in-time features]
        F --> T[Train, calibrate, choose thresholds]
        T --> B[(Model bundle + decision policy)]
    end
    subgraph online["Online: decide payments (Phases 3-5)"]
        PS[Payment system] -->|POST /v1/score| API[Scoring API]
        B --> API
        API --> PG[(PostgreSQL: decisions, labels, outbox)]
        PG --> RL[Outbox relay] --> K[(Redpanda)] --> FC[Feature consumer] --> R[(Redis: account history)]
        R --> API
    end
    subgraph watch["Watch it (Phase 6)"]
        API & RL & FC --> P[Prometheus: metrics, alerts] --> G[Grafana]
    end
    subgraph learn["Learn and release (Phases 7-8, planned)"]
        PG -->|delayed labels| M[Monitor performance and drift]
        M --> RT[Retrain] --> CC[Champion vs challenger]
        CC --> SH[Shadow, canary, rollback]
        SH --> API
    end
    subgraph run["Run it for real (Phases 9-11, planned)"]
        LT[Load and failure tests] --> AWS[Cloud-ready Terraform, not deployed] --> CI[CI/CD on GitHub Actions and hardening]
    end
```

## Key ideas in plain language

| Idea | What it means here |
|---|---|
| **Point-in-time feature** | a feature computed only from what was known *before* the payment (earlier hours or seconds), never from the future or from the label. This prevents the model from cheating. |
| **Chronological split** | train, validation and test are consecutive time periods, never random rows. The model is judged on the future, like a real system. |
| **Validation vs test** | validation is used for every choice (settings, model, thresholds), so its scores are a little optimistic. Test is read once per candidate and is the honest estimate. |
| **Calibration** | making "0.3" mean roughly a 30% chance, so thresholds and costs are meaningful. |
| **Cost-based policy** | the REVIEW and DECLINE cutoffs are chosen to minimize expected money lost (missed fraud, wrong declines, review effort), within a review-queue limit. It is a separate versioned file, so costs can change without retraining. |
| **Idempotent** | sending the same payment twice returns the same stored decision and never creates a second one. |
| **Fail closed** | if the database is down, the API returns an error instead of an answer it could not record. |
| **Transactional outbox** | the decision and a "something happened" event are saved in one database transaction, so an event exists for every decision and never for a lost one. |
| **Online store** | Redis holds each account's recent history for fast feature lookups; if Redis is stale or down, the API computes the same features from PostgreSQL (slower, identical results). |
| **Drift** | live data no longer looks like the training data, or the model's scores shift. |
| **Champion / challenger** | the live model (champion) versus a candidate replacement (challenger), compared on the same recent data before anything changes. |
| **Shadow / canary** | shadow: the challenger scores real traffic but its decisions are only recorded. Canary: it decides a small share of real traffic while being watched. |

## Status of every phase

| Phase | Name | Status | Headline result |
|---|---|---|---|
| 0 | Workspace inspection and plan | **done** | folder layout, dataset location, Polars and canonical-schema decisions |
| 1 | Data foundation | **done** | 6,362,620 PaySim rows validated; chronological split; synthetic generator |
| 2 | Features, models and decision policy | **done** | 34 point-in-time features; 6 trained models plus an anomaly detector; PaySim test PR-AUC 1.0000, 0.62 without the balance artifact |
| 3 | The scoring service | **done** | FastAPI + PostgreSQL; decision in about 40 ms p95; idempotent, fail closed |
| 4 | Streaming and online features | **done** | outbox, Redpanda, Redis store, dead letters; scored-to-Redis p95 about 0.9 s |
| 5 | Containers and the local environment | **done** | 12 containers in 3 profiles; self-healing Redis rebuild in 199 s |
| 6 | Monitoring and alerting | **done** | 23 alerts with runbooks, 3 dashboards, 2 exporters |
| Interlude | Second dataset, costs, queue capacity | **done** | IEEE-CIS test PR-AUC 0.556; sourced costs; review queue 2.79% of a 3% limit |
| 7 | Learning from outcomes | **done** (5 of 5 parts) | delayed labels, performance and drift monitoring, retraining, champion/challenger |
| 7.5 | Unified transaction lifecycle | **done** | [Lifecycle validation and rollout gaps](docs/phase_7_5_10.md) |
| 8 | Safe model rollout | done | [Shadow, canary, rollback](docs/phase_8.md) |
| 8.5 | Interactive RiskStream Operations Console | complete | [8.5.14 integration evidence](docs/phase_8_5_14.md) |
| 9 | Load, scale and failure testing | **in progress** (9.1–9.4 of 15) | [plan and targets](docs/phase_9.md) |
| 10 | Cloud-ready Terraform, not deployed | planned, **will never be applied** (your decision, cost) | Terraform that passes `terraform validate`, cost estimate, diagram, runbook |
| 11 | CI/CD on GitHub Actions and hardening | planned | automated checks without AWS; deploy step written but manual and disabled |

Current size: 31 test files, **356 tests** (334 passed and 22 skipped in the last run with the live services stopped; the previous 327 passed with them running), 15 architecture
decision records, 3 dashboards, 23 alert rules.

## How the phases hand over to each other

Each phase's output is the next phase's input. This is the chain, with the concrete artifacts:

| From | Artifact handed on | Used by |
|---|---|---|
| Phase 0 | folder layout, dataset in `data/raw/paysim/`, Polars + canonical schema | every later phase |
| Phase 1 | `data/interim/<ds>/transactions.parquet`, `rejected.parquet`, `manifest.json`, splits, EDA | Phase 2 features |
| Phase 2 | feature registry (version `1.0.0`), model bundle in `models/candidates/`, policy in `models/policies/`, MLflow runs | Phase 3 serves exactly these files |
| Phase 3 | API, PostgreSQL schema (7 tables, 3 migrations), 6.24M-row history, `outbox_events` | Phase 4 publishes the outbox |
| Phase 4 | topics, Redis online store, replay tool, freshness rules, DLQ | Phase 5 containers run all of it |
| Phase 5 | one image, Compose profiles, MLflow server, Prometheus and Grafana containers | Phase 6 monitors them |
| Phase 6 | metrics, alerts, dashboards, runbooks | Phase 7 adds drift and performance to the same system |
| Interlude | IEEE-CIS adapter and features, per-dataset costs, queue-limit metric | Phase 7 uses both datasets |
| Phase 7 | registered challenger, evaluation records, promotion rule, monitors | Phase 8 rolls a challenger out safely |
| Phase 8 | multi-model serving, shadow and canary records, rollback | Phase 9 load-tests it |
| Phase 9 | measured capacity, SLOs, failure catalogue | Phase 10 sizes the cloud setup |
| Phase 10 | Terraform code, environment definitions | Phase 11 automates delivery |

## Ground rules

These were set at the start and apply to every phase:

- **No fabricated numbers.** Every metric is measured, and reports state their limits.
- **No AWS resources are created.** You decided not to deploy because of cost; Terraform is only validated.
- **You install Python packages.** I update `requirements.txt` and ask.
- **Each phase ends with a report:** what was implemented, files, decisions, commands, test results,
  known issues and the next command.
- **The test set is read once per candidate.** If it is read again, the report says so.
- **Labels are simulated** from the datasets' own `isFraud` columns. They illustrate the process; they are
  not real chargebacks.

---

# Part B: Completed phases

## Phase 0: Workspace inspection and plan

### Goal
Look at what existed, settle the open choices with you, and agree a phase plan before writing code.

### Status
**Done.** No application code. The output was decisions and a layout.

### Built on
Nothing before it. Inputs were the project specification, the PaySim CSV you downloaded, and your machine
(Windows, Python 3.14 virtual environment, 5.9 GB RAM, Docker Desktop).

### What was done
- Inspected the workspace and found the dataset.
- Asked three questions, answered by you:

  | Question | Your answer |
  |---|---|
  | Where should the raw CSV live? | move it to `data/raw/paysim/` |
  | Which Python environment? | the existing virtual environment, with `requirements.txt` (you install packages) |
  | Which dataframe library? | Polars, chosen as the best fit for 6.36M rows on a small laptop |

- Fixed the folder layout that every later phase uses:
  `configs/` (versioned settings), `src/riskstream/` (code), `tests/`, `docs/`, `data/` (git-ignored),
  `models/` (git-ignored), `reports/`, `scripts/`, `infrastructure/`.
- Agreed the phase plan (0 to 11) and the rule that each phase ends with a report.

### Key decisions
Polars and a canonical schema ([ADR 0001](docs/decisions/0001-polars-and-canonical-schema.md)); Pandas with
Pandera was rejected.

### Handed to the next phase
The layout, the dataset in place, and the toolchain decisions.

### Left for later
Everything else.

### Example workflow
Check that the workspace is ready (what you would do on a fresh machine):

```powershell
python --version                       # 3.14.x
python -m pip install -r requirements.txt
dir data\raw\paysim                    # the PS_..._log.csv file must be here
dir data\raw                           # ieee-cis, BAF and credit-card-fraud are here too (used later)
```

---

## Phase 1: Data foundation

### Goal
Turn a raw CSV into trustworthy, validated, time-ordered data that every later step can rely on, and
make sure no step can leak the future into the past.

### Status
**Done.**

### Built on
Phase 0: the folder layout, the PaySim file and the Polars decision.

### What was built

| Component | What it does | Where |
|---|---|---|
| Configuration | secrets and machine settings from `.env`; versioned settings from `configs/*.yaml`; paths resolved from the project root so commands behave the same from any folder | `config.py`, `configs/` |
| Logging | readable text by default, JSON on request; every record carries request and correlation ids; sensitive fields are masked | `logging_config.py` |
| Canonical schema | one internal transaction format (14 columns), each marked "known when scoring?" so post-transaction values can never be used by mistake | `data/schema.py` |
| PaySim adapter | maps PaySim columns to the schema; PaySim has no transaction id, so `ps_0000000`-style ids are derived from the row position | `data/adapters/paysim.py` |
| Validation | **structural** checks fail the dataset; **row** checks quarantine bad rows with a reason (tolerance 0.1%); **info** checks only measure | `data/validation.py`, `data/ingestion.py` |
| EDA | class balance, fraud by type and hour, amount and balance behaviour, missing values | `data/eda.py`, `reports/eda/` |
| Chronological split | train, validation and test are consecutive time ranges | `data/splitting.py` |
| Synthetic generator | seeded data in PaySim's format for tests and demos; never used to report model quality | `data/synthetic_generator.py` |
| Data dictionary | generated documentation of every column | `scripts/generate_data_dictionary.py` |

### Key decisions
- **Chronological split at steps 595 and 669** ([ADR 0002](docs/decisions/0002-chronological-split-boundaries.md)).
  PaySim's volume collapses late in the month, so the boundaries were placed to give about 80/10/10% of the
  *fraud cases*, even though the row shares are 98.1/0.8/1.1%. A random split was rejected because it lets
  the model see the future.
- **Quarantine, don't delete.** Bad rows go to `rejected.parquet` with a reason.

### Results
Verified on the real file (`data/interim/paysim/manifest.json`):

| Fact | Value |
|---|---|
| Rows | 6,362,620; 0 rejected, 0 duplicates, 0 missing values |
| Time | 743 hourly steps |
| Fraud | 8,213 rows (0.1291%), only in TRANSFER and CASH_OUT |
| Train (steps 1-595) | 6,244,474 rows (98.1%), 6,571 fraud (80.0% of fraud) |
| Validation (596-669) | 49,620 rows (0.8%), 804 fraud (9.8% of fraud) |
| Test (670-743) | 68,526 rows (1.1%), 838 fraud (10.2% of fraud) |
| Destinations seen in training | 53% (validation), 54% (test) |

### Problems found and how they were solved
| Problem | Solution |
|---|---|
| Time-based splitting by row share would have left almost no fraud in validation and test | boundaries chosen on fraud share (ADR 0002) |
| Logic that is specific to PaySim (destination type from the id prefix, derived ids) could spread into every module | it lives only in the adapter, behind the canonical schema |

### Handed to the next phase
`data/interim/paysim/transactions.parquet`, `rejected.parquet`, `manifest.json` (with the raw file's SHA-256),
the three split files, `split_summary.json`, and the EDA reports. The next phase reads these and nothing else.

### Left for later
Other datasets (the adapter design allows them; IEEE-CIS arrived in the interlude).

### Example workflow
```powershell
# Fast rehearsal on generated data (seconds)
python -m riskstream.cli generate-synthetic
python -m riskstream.cli prepare-data --dataset synthetic

# The real thing (a few minutes)
python -m riskstream.cli prepare-data --dataset paysim
```
You get `reports/eda/paysim/validation_report.md` (every check with its failing-row count),
`reports/eda/paysim/eda_summary.md`, and `data/processed/paysim/splits/split_summary.json`.
If the file were corrupted (say, a negative amount), those rows would appear in `rejected.parquet` with
the reason `negative_amount`, and ingestion would stop if more than 0.1% were bad.

---

## Phase 2: Features, models and decision policy

### Goal
Build features that use only the past, train and compare several model families fairly, calibrate the
scores, and turn probabilities into APPROVE, REVIEW or DECLINE decisions by cost.

### Status
**Done.**

### Built on
Phase 1: the validated data and the three time splits. The split rules decide what each step may read.

### What was built

| Component | What it does |
|---|---|
| **Feature registry** (version `1.0.0`, 34 features) | each feature is declared with its source fields, formula and missing-value meaning |
| **Point-in-time features** | transaction features, origin-balance features, and destination-account behaviour over 24 h and 168 h windows (count, sum, mean, spread, how unusual this amount is, transfer share). A transaction at hour *s* sees only hours before *s*; events in the same hour are excluded because PaySim's order inside an hour is just file position |
| **Offline and online use one formula** | `features/derive.py` is shared, and a parity test proves the offline and online paths agree |
| **Six trained models plus an anomaly detector** | five families (logistic regression, decision tree, random forest, XGBoost, LightGBM), a LightGBM ablation without balance features, and an Isolation Forest. Random-search tuning on validation |
| **Imbalance handling** | training uses all fraud rows and a deterministic 10% of legitimate rows; validation and test keep the true rate |
| **Calibration** | none, sigmoid or isotonic, picked by cross-fitted Brier score on validation |
| **Cost-based thresholds** | REVIEW and DECLINE cutoffs that minimize expected cost within a review-queue limit |
| **Model bundle** | `model.joblib`, `calibrator.joblib`, `metadata.json`, `feature_schema.json`, with a feature-schema hash that is checked on load, and a reload check that predictions are bit-for-bit identical |
| **MLflow tracking** | every trial and run is logged |
| **Separate decision policy** | `tune-policy` writes a versioned policy file for an existing model without retraining |

### Key decisions
- **Point-in-time features, destination-centric** ([ADR 0003](docs/decisions/0003-point-in-time-features.md)).
- **Leakage exclusions and a balance ablation** ([ADR 0004](docs/decisions/0004-leakage-exclusions-and-balance-ablation.md)):
  post-transaction balances, the destination's balances and the simulator's own `isFlaggedFraud` rule are
  never features. A model without the balance features shows how much depends on a simulator artifact.
- **Imbalance, calibration, thresholds** ([ADR 0005](docs/decisions/0005-imbalance-calibration-thresholds.md)).
- **The policy is versioned separately from the model** ([ADR 0006](docs/decisions/0006-decision-policy.md)),
  with a wrong-decline cost that grows with the amount: 25 + 2% of the amount. Review costs 5, reviewers
  stop 95% of fraud, and the review queue is limited to 2% of payments.

### Results
First PaySim run (`reports/model_evaluation/20261120113918-paysim/report.md`, about 17 minutes on the laptop):

| Model | Validation PR-AUC |
|---|---:|
| **LightGBM (selected)** | **0.9999** (test 1.0000: all 838 test fraud rows flagged, 62 false positives among 67,688 legitimate rows) |
| Logistic regression | 0.9997 |
| XGBoost, random forest | 0.9996 |
| Decision tree | 0.9988 |
| **LightGBM without balance features (ablation)** | **0.6222** |
| Isolation Forest | 0.0268 |

**These scores are a simulator artifact.** In 97.82% of PaySim fraud rows the amount equals the sender's whole
balance, which never happens for legitimate transfers. Without the balance features the score falls to 0.62,
and that is the more honest indicator. Even 0.62 describes a simulator, not real fraud.

The decision policy for the selected model sends 0.11% of validation payments to REVIEW and declines 1.62%.

### Problems found and how they were solved
| Problem | Solution |
|---|---|
| The first run used a flat wrong-decline cost of 50, so REVIEW was never chosen | cost scaled with the amount, policy separated from the model, sensitivity table added |
| Isotonic calibration slightly lowered PR-AUC by merging scores into ties | calibration is chosen by Brier score and documented as a trade-off |
| Validation is used for several choices, so its numbers are optimistic | reports say so; only test metrics are called estimates, and test is read once (a test enforces it) |

### Handed to the next phase
- The model bundle in `models/candidates/20261120113918-paysim-lightgbm/`.
- The policy file in `models/policies/.../policy-2.0.0-20261120124614.json`.
- The feature registry, whose schema hash the serving code must match.
- MLflow runs and the evaluation report.

### Left for later
- Registering and promoting models in MLflow's registry (Phase 7).
- An amount-aware policy, which decides by expected cost per payment instead of a probability cutoff
  (Phase 8, where policy changes can be shadowed first).
- Explanations of individual decisions (not built).

### Example workflow
```powershell
python -m riskstream.cli build-features --dataset paysim     # point-in-time tables per split
python -m riskstream.cli train --dataset paysim              # about 17 minutes; or --dataset synthetic for seconds
python -m riskstream.cli tune-policy --dataset paysim        # thresholds, no retraining
```
Outputs: a report in `reports/model_evaluation/<version>/report.md` (comparison table, test results, plots),
a bundle under `models/candidates/`, a policy under `models/policies/`, and a policy report under `reports/policy/`.
To explain a result to someone: open the report, show the ablation row (0.62) next to the headline (0.9999),
and say why they differ.

---

## Phase 3: The scoring service

### Goal
Expose the model as a service that other systems can call, store every decision safely, and never answer
in a way it could not record.

### Status
**Done.**

### Built on
Phase 2: the model bundle, the policy file and the feature registry (the service refuses a model whose
feature-schema hash does not match).

### What was built

| Component | What it does |
|---|---|
| **FastAPI service** | synchronous handlers in a thread pool (16 threads) |
| **Request protection** | request id, 16 KB body limit, load shedding above 64 in-flight requests, API-key authentication, per-key rate limit (200 per second, burst 400), strict validation |
| **API keys with roles** | stored only as SHA-256 hashes; roles `scorer`, `reader`, `labeler` |
| **PostgreSQL storage** | 7 tables (below), Alembic migrations, two database roles: an owner for migrations, and an application role with no DELETE or DDL |
| **Idempotency** | the same `transaction_id` with identical content returns the stored decision (200); different content is a conflict (409) |
| **Fail closed** | if the database or model is unavailable the API returns 503; it never makes an unrecorded decision |
| **Transactional outbox** | the transaction, prediction and an event row are committed together |
| **History seeding** | `seed-history` loaded 6.24M historical rows (647 s) so behavioural features match training conditions |
| **Parity checks** | `check-serving-parity` scores dataset rows through the service and compares them with the offline features |
| **Labels endpoint** | records the known outcome with its source and the time it became available; never overwrites |

Database tables:

| Table | Purpose |
|---|---|
| `transactions` | every scored payment (masked on read) |
| `predictions` | probability, decision, model and policy versions, feature source; unique per (transaction, **role**) |
| `labels` | known outcomes, with `available_at` for delayed-label analysis |
| `outbox_events` | events waiting to be published |
| `model_deployments` | which model and policy each instance activated |
| `model_evaluations` | champion vs challenger results (created now, written from Phase 7) |
| `audit_events` | traceable events such as model loads |

Endpoints are documented in [docs/api.md](docs/api.md): `POST /v1/score`, `GET /v1/transactions/{id}`,
`GET /v1/predictions`, `GET /v1/model`, `POST /v1/labels`, `/health/live`, `/health/ready`, `/metrics`.

### Key decisions
[ADR 0007](docs/decisions/0007-inference-service-design.md): synchronous handlers in a thread pool (an async
database layer was rejected as unneeded complexity at this scale); fail closed; idempotent by id plus a hash of
the request; the transactional outbox instead of writing to a broker inside the request.

### Results
- Decision latency about 35 to 40 ms at the 95th percentile, measured later by Prometheus.
- Serving parity: 0 mismatches between the service's features and the offline features on 11,805 PaySim
  transactions.
- 130 tests passing at the end of the phase.

### Problems found and how they were solved
| Problem | Solution |
|---|---|
| The first database migration hung: `localhost` resolved to IPv6 first and each connection waited 5 seconds | the services use `127.0.0.1` |
| Parity checks left scored rows behind, which broke repeating them | parity runs inside a rolled-back transaction by default (`--commit` keeps rows) |
| Demos could not reuse a step that was already scored | `delete-scored` (needs `--yes`) and `history-status` (finds the next step and any gap) |
| Features at serving time need history, and an empty database makes every account look new | the 6.24M-row backfill and a step index (migration 0002) |

### Handed to the next phase
A working API, the schema with `outbox_events` filling up with one event per decision, and a stored history
the streaming layer can reuse. The `predictions.role` column and the `model_deployments` and
`model_evaluations` tables were created now on purpose, for Phases 7 and 8.

### Left for later
- Faster feature lookups than PostgreSQL queries (Phase 4).
- Serving more than one model, and shadow predictions (Phase 8).
- Per-process rate limits are approximate across several copies; real capacity is unmeasured (Phase 9).

### Example workflow
```powershell
docker compose up -d postgres
python -m riskstream.cli db-upgrade
python -m riskstream.cli create-api-key --name demo --roles scorer,reader,labeler   # prints the key once
python -m riskstream.cli serve                                                       # http://127.0.0.1:8000/docs

$key  = Get-Content secrets\demo_api_key.txt
$body = @{ transaction_id="demo-1"; timestamp="2026-01-25T10:30:00Z"; type="TRANSFER"; amount=4500;
           orig_account_id="C1231006815"; orig_balance_before=4500;
           dest_account_id="C553264065"; dest_type="CUSTOMER" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/score -Headers @{ "X-API-Key" = $key } `
                  -ContentType "application/json" -Body $body
```
You get `fraud_probability`, `decision`, `risk_level`, the model and policy versions and the timings. Send the
same request again: it returns 200 with `idempotent_replay: true` and the same decision. Change the amount but
keep the id: 409. Stop PostgreSQL: 503, and no decision is made.

---

## Phase 4: Streaming and online features

### Goal
Keep each account's recent history fresh within about a second, without making the API wait for the
database, and make sure no event is lost or counted twice.

### Status
**Done.**

### Built on
Phase 3: the outbox rows written with every decision, the PostgreSQL history, and the idempotent API.

### What was built

| Component | What it does |
|---|---|
| **Outbox relay** | reads unpublished outbox rows (`FOR UPDATE SKIP LOCKED`, so several relays can run) and publishes them to Redpanda; marks them only after the broker confirms |
| **Redpanda topics** | `transactions.ingested`, `.scored`, `.labeled`, `.dlq`; 6 partitions each; keyed by destination account so one account's events stay in order |
| **Feature consumer** | applies each scored event to Redis in one atomic Lua script that also records the event id, so redelivery is ignored |
| **Redis online store** | per-account window buckets and lifetime statistics (32,768 packed hashes), about 289 MB for the full PaySim history, no persistence, `noeviction` |
| **Freshness rules** | the API uses Redis only while relay and consumer heartbeats are recent, the backlog and lag are small and Redis answers within 50 ms; otherwise it falls back to PostgreSQL with identical feature logic |
| **Scoring worker** | reads `transactions.ingested` and calls `POST /v1/score` |
| **Replay tool** | publishes dataset transactions as a live stream; `--barrier` waits for each hour to be applied before sending the next |
| **Dead-letter queue** | messages that can never succeed (permanent errors) go to `transactions.dlq`; transient errors block and retry instead |
| **Bootstrap** | rebuilds Redis from a PostgreSQL snapshot |

### Key decisions
[ADR 0008](docs/decisions/0008-streaming-and-online-store.md): an outbox relay with at-least-once delivery plus
deduplication downstream, because exactly-once across PostgreSQL, Redpanda and Redis does not exist. Change data
capture (Debezium) was rejected as too heavy for this scale. Redis persistence was rejected because a restored
snapshot could disagree with committed stream offsets.

### Results
- Scored payment reaches Redis in about 0.17 s (median) and 0.9 s (95th percentile). This was measured after the phase, in Phases 5 and 6, at low request rates (not a load test).
- End to end: 0 mismatches between Redis-served features and offline features.
- Failure tests, all live:

  | Failure | What happened |
  |---|---|
  | Redis paused | 865 requests scored with the PostgreSQL fallback, none lost; the consumer applied its backlog on recovery |
  | Feature consumer killed | the API noticed within seconds and fell back; 14 pending events applied after restart |
  | Redelivery | 12,739 duplicate events skipped by event id |
  | Poison message | went to the DLQ, the stream continued |

- 184 tests passing at the end of the phase.

### Problems found and how they were solved
| Problem | Solution |
|---|---|
| A dead consumer was not detected quickly enough | the relay now measures lag and progress from the broker, so a dead consumer is noticed even though it cannot report |
| After Docker restarted, Redis was empty and the status showed `not_bootstrapped` | the rebuild became automatic in Phase 5 |
| Events from one hour could reach Redis after the next hour was scored in a fast simulation | `replay --barrier` |

### Handed to the next phase
All processes (API, relay, consumer, worker, replay), the topics, the Redis store and the freshness rules,
running as separate terminals that Phase 5 puts into containers. Prometheus metrics for each process already exist.

### Left for later
- Real throughput and the scaling limit (Phase 9). Latency here is measured at low rates only.
- A known window of up to 15 seconds after a consumer dies in which requests may use slightly stale history
  (documented in [docs/streaming.md](docs/streaming.md); impossible to hit with real hourly time).

### Example workflow
```powershell
docker compose --profile app up -d
python -m riskstream.cli history-status --dataset paysim            # prints next_step, e.g. 620
python -m riskstream.cli replay --dataset paysim --from-step 620 --steps 1 --rate 100 --barrier
python -m riskstream.cli stream-status                              # backlog, lag, topic sizes, store verdict
python -m riskstream.cli verify-predictions --dataset paysim --from-step 620 --to-step 620
```
`replay` publishes the hour's payments, the worker scores them, the relay publishes the events, the consumer
updates Redis, and the barrier moves on only after that. `verify-predictions` compares what the API used with
the offline features and reports mismatches (expected: 0).
To show resilience: `docker pause riskstream-redis-1`, replay another hour, and watch every request still get
a decision with `feature_source = postgres_fallback`; `docker unpause riskstream-redis-1` and it recovers.

---

## Phase 5: Containers and the local environment

### Goal
Run the whole system from one command, on one laptop, and let it recover by itself.

### Status
**Done.**

### Built on
Phases 3 and 4: every process that was a terminal command is now a container.

### What was built

| Component | What it does |
|---|---|
| **One application image** | `python:3.14-slim`, non-root user, 1.73 GB; the API, relay, consumer, worker, migrations and MLflow all use it |
| **Compose profiles** | `app`, `observability`, `mlflow`: start only what fits in memory |
| **MLflow server** | experiment tracking on a PostgreSQL database `mlflow`, artifacts served through the server |
| **Self-healing Redis** | the feature consumer rebuilds Redis from PostgreSQL when it is empty, and exits with code 3 so the container restarts if the store disappears while running |
| **Prometheus and Grafana** | started here with the data source only; dashboards and alerts came in Phase 6 |
| **Limits and ports** | per-container memory limits; every port bound to `127.0.0.1` |

### Key decisions
[ADR 0009](docs/decisions/0009-local-container-environment.md): one image for everything; profiles instead of an
always-on stack because the laptop has about 1 GB free; no Kubernetes before AWS.

### Results
- First build 790 s, cached rebuild 16 s.
- The containerized pipeline scored 3,890 payments with 132,260 features that matched the offline features
  exactly (0 mismatches).
- Redis rebuilt itself after a restart with no manual step: **562 s at first, 199 s after the faster-bootstrap
  work** (bootstrap itself 517 s down to 121 s, peak memory 851 MB).
- 188 tests at the end of the phase, 209 after the follow-ups below.

### Problems found and how they were solved
| Problem | Solution |
|---|---|
| MLflow was killed for memory at both 512 MB and 1 GB | its server-side job runner (which started about 9 extra processes) is not used here and was switched off |
| The first faster bootstrap used all 1.5 GB and was killed | the work is split into 8 groups; peak 851 MB |
| A killed rebuild left a 30-minute lock that blocked recovery | the lock is a 30-second lease renewed every 10 seconds |
| Kafka tests leaked 12 topics per run and filled Redpanda | test topics use exact timestamped names, are cleaned up reliably, and leftovers older than 10 minutes are removed safely; Redis database 0 is never touched |

### Handed to the next phase
A reproducible environment with every service reporting metrics, which is what Phase 6 monitors. The commands to
start it are in [docs/local_environment.md](docs/local_environment.md).

### Left for later
This is local only. Nothing runs in the cloud; a real deployment is Phases 10 and 11.

### Example workflow
```powershell
docker compose build
docker compose --profile app --profile observability --profile mlflow up -d
docker compose --profile app --profile observability --profile mlflow ps       # about 12 containers

# self-healing demo: wipe Redis and watch it rebuild
docker compose restart redis
docker compose logs -f feature-consumer                                         # exits (code 3), restarts, rebuilds
curl.exe -s http://127.0.0.1:8000/health/ready                                  # degraded, then ready
docker compose --profile "*" down                                               # stop everything (data kept)
```
URLs: API http://127.0.0.1:8000/docs, MLflow http://127.0.0.1:5000, Prometheus http://127.0.0.1:9090,
Grafana http://127.0.0.1:3000.

---

## Phase 6: Monitoring and alerting

### Goal
Know when something is wrong before a user does, and know what to do about it.

### Status
**Done.**

### Built on
Phase 5: containers whose processes already expose Prometheus metrics, plus Prometheus and Grafana.

### What was built

| Component | What it does |
|---|---|
| **Alert rules** | 23 alerts and 6 recording rules in `infrastructure/prometheus/alerts.yml`, each with a severity and a link to its runbook |
| **Redis and PostgreSQL exporters** | server-side health (memory, connections, up or down); PostgreSQL uses a statistics-only role |
| **New API metrics** | whether Redis features are usable and why, database pool capacity |
| **Three Grafana dashboards** | API and Infrastructure, Streaming and Online Features, Model Serving; generated by a script so they are reviewable and tested |
| **Runbooks** | one section per alert: meaning, impact, how to confirm, how to fix, how to verify |
| **JSON logs with service identity** | `service`, `instance`, `environment` on every line |
| **Tests** | promtool unit tests for every alert; Python tests that dashboards match their generator, every query uses a known metric, and every alert has a runbook |

### Key decisions
[ADR 0010](docs/decisions/0010-observability.md): official exporters instead of custom collectors; exporter timeouts
below the scrape timeout so a hung dependency reports "down"; freshness exported by the API itself with the same
function the scoring path uses; dashboards generated, not hand-edited.

### Results
- Live check: 8 of 8 targets up, all rules healthy, every dashboard query returns without error, 3 dashboards loaded.
- Failure drills worked as designed: pausing Redis fired `RedisDown` after 1 minute and `OnlineStoreUnusable`
  after 10; stopping the relay fired `ServiceDown`; all cleared after recovery.
- 232 tests at the end of the phase.

### Problems found and how they were solved
| Problem | Solution |
|---|---|
| The PostgreSQL exporter reported "down" while PostgreSQL was healthy | the monitoring role was not allowed to connect to the database; granted, and a test checks every login role |
| A paused Redis did not fire `RedisDown` | the exporter waited 15 s but a scrape is limited to 5 s, so the metric vanished; exporter timeouts are now 2 s |
| Ratio graphs were blank without errors | a missing error counter made the ratio empty; rules use `or vector(0)` |
| Dashboard screenshots showed `p95 = 1.9 s` while idle, two boxes for one value, and a decisions graph that looked like all REVIEW | percentiles hidden below 20 requests, stats read the current value, one series per stat, decisions not stacked, fixed axis ranges, `ApiHighLatency` ignores very low traffic |
| A first request after 40 idle minutes took 1.1 s | the Docker VM was swapping; not a code fault, documented |

### Follow-up inside this phase: the review queue
The review-queue work (below, in the interlude) added the 23rd alert, a dashboard panel and a runbook section.

### Handed to the next phase
Metrics, alerts, dashboards and runbooks that Phase 7 extends with drift and labelled performance. The
Prometheus alert for the review queue already compares live traffic with a limit read from the policy.

### Left for later
- Model quality over time: labelled performance and data drift (Phase 7).
- Notification routing (Slack, PagerDuty). Locally, alerts appear in Prometheus and Grafana only; routing is a
  deployment concern (Phases 10 and 11).
- Load-test numbers for thresholds that are currently set from low-rate measurements (Phase 9).

### Example workflow
```powershell
docker compose --profile app --profile observability up -d
python scripts\check_dashboards.py            # targets, rules, every panel query, Grafana provisioning
docker run --rm -v "${PWD}\infrastructure\prometheus:/p" --entrypoint promtool prom/prometheus:v3.5.0 test rules /p/tests/alerts_test.yml

# a failure drill
docker pause riskstream-redis-1               # about 1 min: RedisDown fires; about 10 min: OnlineStoreUnusable
docker unpause riskstream-redis-1             # alerts clear within a minute
```
Open http://127.0.0.1:9090/alerts and Grafana (folder RiskStream). For any alert, open its section in
[docs/incident_runbooks.md](docs/incident_runbooks.md) and follow it.

---

## Interlude: the second dataset, costs and queue capacity

This work sits between Phase 6 and Phase 7. It is not a numbered phase, but Phase 7 depends on it.

### Goal
Replace "the model scores 0.9999 on a simulator" with a realistic number, and make the decision policy and
review queue defensible.

### Status
**Done**, offline only.

### Built on
Phases 1 and 2 (the same pipeline ideas), Phase 6 (the alerting system for the queue).

### What was built

| Part | What it does |
|---|---|
| **IEEE-CIS pipeline** | its own adapter, validation, EDA and day-based split (days 0-120 / 121-150 / 151-181, 71 / 14 / 15% of rows); the training, calibration, policy and bundle code is reused |
| **Features** (`ieee-1.1.0`, 442) | Vesta's columns, frequency-coded categories learned from training rows only, and per-client history; a model that uses none of our history features was selected |
| **Behaviour-feature investigation** | the first version made validation *worse*; a validation-only experiment found the card-group features harmful, removed them, and showed per-client "novelty" features add nothing |
| **Sourced cost assumptions** | per-dataset costs, each marked sourced, derived, measured or assumed, with links; 11 sensitivity scenarios; checked by tests |
| **Review-queue capacity** | thresholds are planned for 75% of the queue limit; the limit is a live metric; `ReviewQueueOverCapacity` alerts when the 24-hour share stays above it |

### Key decisions
[ADR 0011](docs/decisions/0011-ieee-cis-offline-dataset.md) (IEEE-CIS offline only),
[ADR 0012](docs/decisions/0012-ieee-cis-cost-assumptions.md) (costs),
[ADR 0013](docs/decisions/0013-review-queue-capacity.md) (queue). IEEE-CIS is **not** served through the API:
that would need a new request format and online features, and is better done after Phase 8.

### Results

| IEEE-CIS | Validation | Test |
|---|---:|---:|
| Selected model PR-AUC | 0.624 | **0.556** (ROC-AUC 0.910) |
| Earlier feature version (1.0.0) | 0.595 | 0.530 |
| Fraud reviewed or declined | 63.3% | 60.8% |
| Review queue against a 3% limit | 2.21% | 2.79% (was 3.73% before headroom) |
| Cost reduction vs approving everything | 53.9% | 46.0% |

The test set has been read **twice** (once per feature version); this is stated wherever the number appears.

### Problems found and how they were solved
| Problem | Solution |
|---|---|
| Joining identity data reordered the rows (2,332 time-order violations) | `maintain_order="left"`, plus a regression test |
| Our history features lowered validation PR-AUC | validation-only experiments with confidence intervals; card-group features removed; the feature set became a tuned choice |
| Costs were PaySim's, with no basis for e-commerce | sourced and derived costs, with the weakest numbers flagged |
| The threshold search grid was too coarse at 3.5% fraud | 1,200 steps, chosen on validation |
| The review queue was 3.73% against a 3% limit on test | headroom measured on validation, a live limit metric and an alert |

### Handed to the next phase
Both datasets ready for drift and retraining; costs and a queue limit that monitoring can compare with; the
unresolved idea of capacity-aware cutoffs; and a clean-estimate problem (the IEEE-CIS test set was read twice)
that new labelled periods will solve.

### Left for later
IEEE-CIS online; Credit Card and BAF datasets; real merchant costs (the policy stays `unapproved`).

### Example workflow
```powershell
$env:MLFLOW_TRACKING_URI = "sqlite:///$($PWD -replace '\\','/')/mlflow.db"   # when the MLflow container is off
python -m riskstream.cli prepare-data   --dataset ieee_cis    # 27 s
python -m riskstream.cli build-features --dataset ieee_cis    # 14 s
python -m riskstream.cli train          --dataset ieee_cis    # about 55 min, stop Docker first (peak 2.5 GB)
python -m riskstream.cli tune-policy    --dataset ieee_cis    # policy ieee-1.1.0 with 12 scenarios
python scripts\review_queue_analysis.py --dataset ieee_cis --bundle models\candidates\20261124083727-ieee_cis-lightgbm_no_behavior
```
Read `docs/ieee_cis.md` for the results and `reports/policy/` for the sensitivity table.

---

# Part C: Planned phases

> **Scope note.** These phases follow the roadmap in the README and the hooks already built into the code and
> database. They are plans, not promises of exact commands or numbers. Before each phase starts, its scope and
> the open decisions are confirmed with you. Example workflows below are **illustrative**: the commands marked
> *(planned)* do not exist yet.

## Phase 7: Learning from outcomes

### Goal
Keep the model correct after it is deployed: measure real performance once labels arrive, detect when data or
scores shift, retrain, and replace the live model only when a candidate is clearly better.

### Status
**Done: all five parts (delayed labels, performance tracking, drift monitoring, retraining, champion/challenger).** See [Progress](#progress) below.

### Progress

| Part | Status |
|---|---|
| **1. Delayed labels** | **Done** |
| **2. Real performance tracking** | **Done** |
| **3. Drift monitoring** | **Done** (own PSI/KS engine; Evidently HTML report not built) |
| **4. Retraining pipeline** | **Done** (Prefect flow, host only, no server) |
| **5. Champion/challenger** | **Done** (real challenger rejected by the rule; promotion path tested) |

#### Part 1: delayed labels (done)

**What was built.** `configs/labels.yaml` (every number marked as an illustrative assumption), the pure label
process `src/riskstream/labels/process.py`, the delivery code `src/riskstream/labels/sender.py`, and the command
`python -m riskstream.cli send-labels`.

**What a label means in the simulation.** The true outcome comes from the dataset; what the system *sees* depends on
its own decision, as in real life:

| Decision | Fraud | Legitimate |
|---|---|---|
| APPROVE | a **chargeback** label arrives after a random delay | never labelled: no news counts as legitimate once the payment has aged |
| REVIEW | an **analyst** resolves it soon; they stop 95% of fraud (the cost policy's own assumption), the rest return as chargebacks | the analyst confirms it legitimate |
| DECLINE | never labelled: the payment never happens, so its true outcome is never observed (selection bias) | never labelled |

- **Delays** are a lognormal distribution truncated to bounds by rescaling (no artificial pile-up at the edges):
  PaySim chargebacks 2 to 72 hours (median 12), IEEE-CIS 1 to 30 days (median 5); analysts are faster.
- **Reproducible:** each payment's delay and analyst outcome come from a hash of `(seed, purpose, transaction id)`,
  so a payment gets the same label in any batch, order or run. That is what makes resending safe, and the hash
  values are pinned in a test.
- **`label_time` is the simulated "known at" time** (transaction time plus delay). The server's `available_at` is
  the real receipt time, which means nothing when weeks are replayed in minutes, so all monitoring uses `label_time`.
- **Delivery through the real API** (`POST /v1/labels`), so labels get the same validation, idempotency, audit event
  and `transactions.labeled` outbox event as any labeler's. `--as-of-step N` sets the simulated "now": only labels
  known by then are sent, and running again with a later step delivers the rest.
- **Least privilege:** a dedicated `label-sender` key with only the `labeler` role (`LABELER_API_KEY`). Verified: it
  gets 403 on scoring and reading, and 401 without a key.

**Results on the live system** (27,309 PaySim payments scored through the API, steps 596 to 619):

| Check | Result |
|---|---|
| Decisions | 27,002 APPROVE, 39 REVIEW, 268 DECLINE |
| Ground truth join | all 27,309 matched the dataset |
| Delivery as of step 619 | 37 created, 0 errors |
| Resend | **0 created, 37 replayed** (idempotent) |
| Advance to step 625 | **2 created** (the late ones), 37 replayed |
| Database | no duplicate labels; the 39 `transactions.labeled` events are queued in the outbox (the relay is stopped; they publish when it runs) |

**Finding: the live model is perfect on PaySim, so there is nothing to learn from.** The 268 declined payments are
exactly the dataset's 268 fraud rows: nothing fraudulent was approved, so there are no chargebacks, and the only
labels are 39 analyst confirmations of legitimate payments. Declined fraud is never labelled. This confirms the
split of work in this phase: PaySim exercises the plumbing, and the performance, drift and retraining results have
to come from IEEE-CIS.

**Tests.** 24 unit tests for the label process, 15 API tests for delivery (idempotent resend, staged arrival,
conflicts never overwrite, unknown payments, retry with backoff, wrong role, dry run) and 13 for the lock files.
The full suite was **327 tests, all passing**, with the live services up.

#### Part 2: real performance tracking (done)

**What was built.** The pure analytics `src/riskstream/monitoring/performance.py`, the inputs
`performance_sources.py` (IEEE-CIS offline, or the live database), the gauges `performance_metrics.py`, the command
`python -m riskstream.cli monitor-performance`, and a "Labelled performance" row on the Model Serving dashboard.
ADR [0015](docs/decisions/0015-performance-on-matured-labels.md) records the design.

**The rules.** A payment is *matured* when its event time plus the dataset's longest chargeback delay (IEEE-CIS 30
days) is not after "now"; payments inside that window are excluded from every number. A label counts as known only
by its `label_time`, never `available_at`. The *observed* view is what the system can see (APPROVE and REVIEW
payments; declined payments are never labelled). The *oracle* view uses the dataset's truth for all payments, which
only a simulation has; the difference is the selection bias. Weekly buckets start at the simulation epoch; a week with
fewer than 200 matured payments shows counts only. Review share uses all payments of the week against the policy
limit.

**Measured on IEEE-CIS** (model `20261124083727-ieee_cis-lightgbm_no_behavior`, policy `ieee-1.1.0`, scored on the
validation and test splits, 172,979 payments; 92 s and 986 MB peak memory). Labels are simulated.

| Default maturity (720 h) | Observed | Oracle | Bias (oracle - observed) |
|---|---:|---:|---:|
| REVIEW precision | 25.4% | 25.4% | 0.0 points |
| Recall of REVIEW | 31.1% | 16.6% | -14.5 points |
| Recall of REVIEW + DECLINE | not observable | 63.3% | |
| Expected cost per matured payment | 2.590 | 2.905 | 0.315 (all of it wrongly declined legitimate payments, 27,563 in total) |
| Mean predicted vs observed fraud rate | 1.822% vs 1.830% | 3.367% vs 3.367% | |

- Of 172,979 payments, **87,549 matured and 85,430 were excluded as unmatured**: the whole validation split matured, but only 3,895 of
  the 89,325 test payments did (the first day), because the data ends on day 181 and the test period starts on day 151.
  Weeks of June 4 to June 25 have no performance numbers. That is the maturity rule working.
- Declined payments hide 1,378 of the 2,948 matured fraud payments (1,570 are visible as labels). The observed recall
  therefore says "31%" where the like-for-like true value is 17%, and the system's real recall (REVIEW + DECLINE) is
  63%, which labels alone can never show.
- Calibration is close to exact on these weeks (gap -0.001 points, Brier 0.0187, ECE 0.0020), but the validation weeks
  are the period the thresholds and calibrator were tuned on, so this is optimistic.
- Review share over all 172,979 payments was 2.51% against the 3% limit; the weeks of June 11 (3.10%) and June 25
  (3.03%) were above it.

| Shorter maturity (240 h), same run | Observed | Oracle |
|---|---:|---:|
| Matured / excluded payments | 146,835 / 26,144 | |
| REVIEW precision | 22.55% | 22.58% |
| Recall of REVIEW | 30.3% | 16.4% |
| Expected cost per matured payment | 2.549 | 2.934 |

With 240 h, the three test weeks of June 4 to June 18 become measurable: oracle REVIEW precision was 18.2%, 18.6% and
22.4% (week of June 18 partly matured), against 23% to 33% on the four validation weeks, and the cost bias grows to
56,623, of which 50,412 is the wrongly declined payments and about 6,211 is fraud whose chargeback has not arrived
yet. That second part is the late-label bias that the 720 h rule avoids. The longest delays are 30 days.

**PaySim.** The live database was not reachable in this run, so `monitor-performance --dataset paysim` was not run.
The Part 1 result stands: of 27,309 payments, 268 were declined (exactly the fraud payments), there are no chargebacks
and only 39 analyst confirmations of legitimate payments. **PaySim has almost no fraud labels, so there is nothing to
measure there.** Meaningful results come from IEEE-CIS.

**No Prometheus alert was added (deliberate).** The gauges come from an on-demand host command, so a stale value would
drive any alert, and an alert needs a promtool test, which needs Docker (not running). `ReviewQueueOverCapacity`
already covers the live queue share. The new scrape job `performance-monitor` has `tier: batch`, so it cannot trip
`ServiceDown` or `InfraExporterDown`.

**Tests.** 29 new tests: 20 for the analytics (unmatured excluded, `label_time` not `available_at`, a hand-counted
six-cell bias frame, cost equal to `policy_cost`, weekly bucketing, review share, calibration, empty and edge cases,
gauges), 4 for the sources and the parser, 3 for the live database input (SQLite, through the real API) and 2 for the
dashboard and scrape config. The last full run, with the live services stopped, was **334 passed, 22 skipped** (356
tests); the skips are the tests that need PostgreSQL, Redis, Kafka or Docker, including the promtool test. Ruff is
clean. A later run with the services up passed all 356 tests and the promtool rule tests. The dashboard check against
a live Prometheus was not run.

#### Part 3: drift monitoring (done)

**What was built.** `src/riskstream/monitoring/drift.py` (PSI, KS, score drift, decision mix, fraud rate, Markdown
report), `drift_sources.py` (reference sample, baseline window, weekly windows), `drift_metrics.py` (gauges), the
command `drift-report`, a "Data and score drift" row on the Model Serving dashboard, a `drift-monitor` scrape job
(`tier: batch`, port 9105), two alerts with runbooks and promtool tests, and [ADR 0016](docs/decisions/0016-drift-monitoring.md).

**The rules were fixed before the first real run.** A feature is *drifted* at PSI >= 0.25. The alerts are
`FeatureDriftWidespread` (>= 10% of features drifted) and `ScoreDistributionDrift` (score PSI >= 0.25), both silent when
the last run is older than 8 days. Features are compared with a 50,000-row sample of the training split. The score is
compared with a *baseline window* (the first 14 days after training), because a model scores its own training data
differently from new data.

**Measured on IEEE-CIS** (model `20261124083727-ieee_cis-lightgbm_no_behavior`, 407 features, validation and test,
7-day windows, 96 s, 1.46 GB peak memory):

| Check | Result |
|---|---|
| Control: two random halves of the training sample | **0 of 407** features flagged, largest PSI 0.0015 |
| Real weekly windows (6 full weeks) | 4 to 19 features flagged (1.0% to 4.7%); no window reached the 10% alert level |
| Score PSI | 0.001 to 0.026, all stable |
| REVIEW share against the baseline | up 0.15 to 1.11 points |
| Injected drift: +1 SD on 60 random continuous columns of a real window | drifted share 4.7% to **12.8%** (alert level crossed); 34 of 60 injected columns flagged |

**What the numbers show.** The mechanism separates a clean sample (nothing flagged) from injected drift (flagged).
The real windows show moderate change: the largest PSI values come from fields becoming empty more often (the `V` and
`M` columns, KS below 0.04) and from `day_of_week` in a partial final week, not from shifted values. A +1 SD shift is
missed on skewed columns because the standard deviation is mostly outlier spread; PSI is not a detector for every
change.

**Not built.** The Evidently HTML report. Our own Markdown and JSON report carries every number, and Evidently would
not change any of them. It stays optional.

**Tests.** 16 new unit tests, 2 new config tests and 4 new promtool cases (fires after 5 minutes, below the level
does not fire, a stale run is silent, score drift). Full run with the live services up: **374 passed, 0 skipped**.
Ruff is clean. The dashboard check against a live Prometheus was not run.

#### Part 4: retraining pipeline (done)

**What was built.** `src/riskstream/training/retrain.py` (the steps as plain functions), `src/riskstream/flows/retrain.py`
(the Prefect flow), `configs/retrain.yaml`, the command `run-flow retrain`, and
[ADR 0017](docs/decisions/0017-retraining-flow.md). `run_policy_tuning` gained optional validation and test frames so a
challenger is tuned on its own window and never reads the original test split (its policy file has `"test": null`).

**The flow.** Six Prefect tasks, run on the host in ephemeral mode (no server): plan the window, check inputs, fit the
challenger, tune its policy, register it in MLflow, write the report. A failed step stops the flow; nothing after it runs.
The fit is not retried (it is deterministic); the policy step is retried once and the registration twice.

**The rules (fixed before the first run).** Only matured payments are read: day `d` is matured at simulated time `T`
when `d + 1 + 30 <= T` (30 days is the longest chargeback delay). The newest 30 matured days are the validation window
(calibration, thresholds, selection); the days before are the fitting window, with all fraud and the same deterministic
25% negative sample as the original training. The run fails if either window has too little fraud (1,000 to fit, 300 to
validate) or if any row after the cutoff was read. The challenger is saved under `models/challengers/`, never
`models/candidates/`, so "the newest candidate" can never mean a challenger.

**Measured: one real run on IEEE-CIS** (simulated time day 182, model `lightgbm_no_behavior` like the champion, 10
trials, about 17 minutes on this laptop with the Docker stack stopped):

| Item | Value |
|---|---|
| Fitting window | days 0-121: 116,279 rows (sampled), 14,785 fraud |
| Validation window | days 122-151: 85,043 rows, 2,884 fraud |
| Calibration chosen | sigmoid |
| Challenger validation PR-AUC / ROC-AUC / Brier | 0.6197 / 0.9285 / 0.01903 |
| Thresholds (policy `ieee-1.1.0`, unapproved) | REVIEW 0.1590, DECLINE 0.5136; validation review 2.21%, decline 1.79% |
| MLflow | model `riskstream-ieee_cis` version 1, alias `challenger`; no `champion` alias yet |

**What the number means, and does not.** The champion's validation PR-AUC was 0.6238 on days 121-150. The two numbers
come from different windows that both selected and tuned on their own data, so they do not show which model is better.
The honest comparison is part 5, on a window neither has been tuned on. This dataset is 182 days long and the
maturity delay is 30 days, so a retrain at the end uses days 0-121 for fitting and 122-151 for validation: almost the
same data as the champion. The flow works end to end, and the result is a near-twin of the champion.

**Limits.** Labels are the dataset's truth for matured payments; a production retrain would see only the labels the
system observed (declined payments never labelled), which is a known feedback loop and is left open on purpose.
Features and encoders are reused, not refitted. The flow needs the MLflow tracking store reachable: with the container
stopped, pass `--mlflow-uri sqlite:///mlflow.db`. The temporary Prefect server prints a harmless error at exit when
output is redirected.

**Tests.** 12 new: window arithmetic (matured boundary exact, clamp, train-days cap, clock too early), data selection
(only matured days across split files, all fraud kept, negatives deterministic, unmatured fraud never used, window checks),
the whole flow on a tiny dataset (bundle under `challengers`, `candidates` untouched, policy without a test block, new
MLflow version each run and the alias moves), and the real Prefect flow stopping at its first failed step. Full run with
the live services up: **386 passed, 0 skipped**. Ruff is clean.

#### Part 5: champion/challenger and promotion (done)

**What was built.** `src/riskstream/training/compare.py`, `configs/promotion.yaml` (the rule, written before the first
comparison), three commands (`register-champion`, `compare-models`, `promote-model`), and
[ADR 0018](docs/decisions/0018-champion-challenger-promotion.md). Every comparison, passed or not, is stored in
`model_evaluations` with the full evidence and the SHA-256 of the rule it used, plus an `audit_events` row.

**The rule (six gates, all must pass; a tie fails).**

| Gate | Requirement |
|---|---|
| cost improvement | challenger total policy cost at least 1% lower than the champion's |
| cost significance | one-sided 95% lower bound of (champion cost minus challenger cost) above zero, paired day-block bootstrap (2,000 resamples, fixed seed) |
| review queue | challenger's REVIEW share on the window within its policy's queue limit (no stated limit fails) |
| calibration | challenger ECE at most 0.01 and at most 0.002 worse than the champion's |
| ranking | PR-AUC no more than 0.005 below the champion's |
| features | same feature version |

**How the comparison is made fair.** Both models are scored on one matured window later than both validation windows
(champion's ended on day 150, the challenger's on day 151), so neither was fitted or tuned on it: days 152-181, with the
simulated clock advanced to day 212 so every label has matured. Each model decides with its own policy thresholds. Costs use
the dataset truth, because two policies decline different payments and observed labels cannot compare them. In production
that needs shadow mode (Phase 8). The window needs at least 14 days and 300 fraud cases or the comparison refuses to run.

**Promotion needs a person.** `promote-model --approved-by NAME` refuses without a name, without an evaluation, with a
failed evaluation, with an evaluation made against a champion that is no longer the registered one, and for a model that is
already champion. When it succeeds it moves the MLflow aliases (`champion` to the challenger, `previous-champion` to the old
champion, `challenger` removed), writes an approved copy of the policy (the original stays `unapproved`), writes an audit
event and a promotion record under `models/promotions/`. **It does not change what the API serves**; activation is Phase 8.

**Measured: the real comparison** (champion `20261124083727-ieee_cis-lightgbm_no_behavior`, challenger from part 4, 30 days,
85,429 payments, 2,994 fraud):

| | champion | challenger |
|---|---:|---:|
| PR-AUC | 0.5534 | 0.5513 |
| ROC-AUC | 0.9092 | 0.9076 |
| ECE | 0.00450 | 0.00511 |
| total policy cost | 285,780 | 292,012 |
| approve / review / decline | 94.92% / 2.83% / 2.25% | 95.11% / 2.93% / 1.96% |
| fraud approved / reviewed / declined | 1,177 / 506 / 1,311 | 1,210 / 560 / 1,224 |

The challenger was 2.2% more expensive. Its 95% lower bound on the saving was -15,074, and it was cheaper in 9.7% of the
bootstrap resamples. It failed the two cost gates and passed review queue (2.93% of 3%), calibration, ranking and features.
**Decision: rejected** (evaluation 1 in `model_evaluations`). `promote-model` was then run and **refused** it: "Evaluation 1
did not pass". The registry still points `champion` at the original model.

**What it means, and does not.** A model retrained on almost the same data is not better than the one it replaces, and the
rule says so: a tie is not enough to replace a working model. The two models differ by less than the day-to-day noise of a 30-day window.
This is one comparison on one simulated period with the dataset truth as the label, so it is evidence about the mechanism,
not about real fraud. The promotion path itself (a better challenger is promoted) is covered by tests, not by a real promotion,
because no real challenger deserved one.

**Tests.** 24 new: the gates one at a time, each guard failing on its own, inclusive boundaries, feature-version gate, the rule
file matches the ADR, the bootstrap (constant gain, equal costs, noisy against steady, determinism), the window (starts after both
tuning windows, clock too early), and the whole path on a tiny dataset: both models scored, every evaluation recorded, refusals
(no approver, no champion, no evaluation, failed evaluation, stale champion, already champion), and a successful promotion that
moves the aliases and writes the approved policy, audit event and record while leaving the original policy unapproved and serving
unchanged. Two deliberate mutations (skipping the passed check, loosening a boundary) were caught by the tests. Full run with the
live services up: **410 passed, 0 skipped**. Ruff is clean.

### Built on

| From | What Phase 7 uses |
|---|---|
| Phase 3 | `POST /v1/labels`, the `labels` table with `available_at`, the `model_evaluations` table (created for this phase), `model_deployments` and `audit_events` |
| Phase 4 | the `transactions.labeled` topic and the replay tool that produces a realistic stream |
| Phase 5 | the MLflow server, whose model registry is not used yet |
| Phase 6 | Prometheus, Grafana, the alert and runbook pattern, and the review-queue limit metric |
| Interlude | IEEE-CIS (182 days, ideal for time-ordered drift and retraining), the sourced cost policy, and the open question of capacity-aware cutoffs |
| Phase 2 | the training pipeline and the policy tuning, which retraining calls |

### What will be built

| Part | What gets built | Done when |
|---|---|---|
| **1. Delayed labels** | the true label is held back and sent later through `POST /v1/labels` with a seeded random delay, scaled to each dataset (hours for PaySim, days for IEEE-CIS), to imitate chargebacks | a replay produces labels that arrive late, are stored once, and link to the right predictions |
| **2. Real performance tracking** | precision, recall and cost per scoring week, **only for payments old enough for their labels to have matured**; a calibration check (predicted vs observed rate); review queue share against its limit | a dashboard panel shows performance by week, and a test proves unmatured payments are excluded |
| **3. Drift monitoring** | recent traffic compared with the training data: per-feature drift, score distribution, decision mix, then label drift; reports in `reports/drift/`; summary numbers in Prometheus with an alert | injected drift is flagged and a clean window is not |
| **4. Retraining pipeline** | a scheduled Prefect flow: pick the latest matured window, build features, train, calibrate, tune the policy, evaluate, register the result in MLflow as a challenger | one command runs it end to end and leaves a registered challenger with its reports |
| **5. Champion/challenger** | a promotion rule written **before** any comparison; the result recorded in `model_evaluations` | a better challenger is promoted, a worse or equal one is rejected, both tested |

**The promotion rule (proposed).** On the same most recent matured data, the challenger is promoted only if:
its PR-AUC is higher with a paired-bootstrap 95% interval above zero; its policy cost is no worse; its
calibration is not worse beyond a stated tolerance; its review queue stays inside the limit; and its latency and
size are acceptable. Promotion moves a registry alias and writes a `model_deployments` row, and needs a human
approval step and an `approved` policy (today's policies are `unapproved`).

**Carried from the interlude: capacity-aware cutoffs.** A cutoff that adapts to hold the queue near its limit
approves more fraud exactly when fraud is rising. So it is built as a *challenger policy* and compared with the
fixed cutoff on later IEEE-CIS weeks, reporting both the queue size and the fraud stopped, before anyone decides.

### How the work is split between datasets
- **PaySim, live pipeline:** shows the plumbing end to end (labels, monitoring, flows). PaySim's fraud is easy, so
  models barely differ and it cannot show whether a challenger is truly better.
- **IEEE-CIS, offline:** its days 0-181 are replayed in time order: train on early days, monitor on later weeks.
  This is where drift, retraining and champion/challenger give meaningful results, and where the test set gets
  a clean second life through new labelled periods.

### Handed to the next phase
A registered challenger model, its evaluation record in `model_evaluations`, a promotion decision with its
evidence, the label pipeline, and the performance, drift and queue monitors. Phase 8 uses the monitors as
the guardrails for a canary.

### Left for the next phase
Serving two models live at once, shadow scoring, canary traffic, rollback, and the amount-aware policy.

### Decisions made

| Decision | Choice | Why |
|---|---|---|
| **Prefect server** | **No server**: flows run locally (Prefect's ephemeral mode). A server can be started on the host with `prefect server start` when you want the UI for a demo; a real server belongs in Phase 10 | Retraining on IEEE-CIS peaks at about 2.5 GB and needs Docker stopped, so a server container would be down exactly when the flow runs. With the full stack up only about 0.7 GB is free. Retries, logs and run history work without a server. What is lost: built-in schedules, the UI and event-triggered runs. Schedules come from Windows Task Scheduler or a manual command, and promotion needs your approval anyway |
| **Label delay** | **Random**, seeded, scaled to each dataset: PaySim in hours (about 2 to 72 h), IEEE-CIS in days (1 to 30). Most labels arrive within a week, with a long tail. A fixed delay is used only as a unit-test fixture | A fixed delay makes the maturity rule trivially correct (every payment older than the delay is fully labelled). A random delay leaves recent weeks partly labelled, which is the situation the rule exists for. PaySim spans only 743 hours (about 31 days) and its live history is at step 619, so day-scale delays would leave almost nothing matured. The distribution is illustrative, not measured chargeback behaviour |
| **Packages** | `prefect>=3.9,<4`, `evidently>=0.7.23,<0.8`, `wrapt>=2.5,<2.6` added to `requirements.txt`; **you install them** | compatibility checked, see below |

### Installation check and findings (Python 3.14.3, Windows)

A dry run (`pip install --dry-run --only-binary=:all:`) showed both packages resolve together, changing one
installed package (`redis` 8.1.0 to 8.2.0). After you installed them, the checks that matter were run:

| Check | Result |
|---|---|
| `pip check` | no broken requirements; versions as planned (Prefect 3.9.6, Evidently 0.7.23, `wrapt` 2.5.2 stable) |
| Prefect without a server | **works.** A flow whose task failed twice then succeeded finished `Completed` after 3 attempts; a failing flow ended cleanly as `Failed`. It uses a temporary local server and a SQLite file under `logs/prefect_home` (first run 37 s, one-time database setup) |
| Full test suite after the `redis` upgrade | all tests passed, including the Redis integration tests against the live store |
| **Evidently 0.7.23** | **installs but does not import** on pandas 3.1.1: it needs a private pandas function (`infer_dtype_from_object`) that pandas removed. It is used in exactly one place, a legacy column-type test (`evidently/legacy/tests/data_integrity_tests.py`); the import is what breaks. 0.7.23 is the latest release |
| Evidently with a one-function shim (experiment only) | **works and is correct**: on a 442-column test it flagged exactly the 45 columns that were shifted, and stayed quiet on a clean window |
| Evidently cost on wide data | 442 features: **96 s and about 1.0 GB for 5,000 rows**, 142 s and 1.9 GB for 20,000 rows, 35 MB HTML reports |

**Recommendation for part 3 (drift): our own drift engine, with Evidently only for the readable report.**
- **Numbers and alerts** (PSI, KS and score drift, exported to Prometheus) come from our own code: seconds, little
  memory, no dependency on a patched third-party import, and testable against known shifts.
- **Evidently** produces the HTML report on a sample, behind one isolated compatibility module that installs the
  shim only when the pandas function is missing, with a test that fails loudly if Evidently's behaviour changes.
- **Cross-check:** both engines run on the same injected drift, and our numbers must flag the same columns as
  Evidently. That checks our implementation against an independent one.
- Pinning pandas below 3 to make Evidently import was rejected: it would change a core dependency of the whole project
  for a reporting tool.
- This is a recommendation, not a locked decision; it can be revisited when part 3 starts.

**Lock files.** The Docker image installs `requirements-lock.txt`, and Prefect plus Evidently would have added about
95 packages (statsmodels, nltk, plotly and more) to every container, although flows and reports run on the host.
So there are now two locks, generated by `scripts/update_locks.py`:

| File | Contents | Used by |
|---|---|---|
| `requirements-lock.txt` | **runtime**: 111 packages, the transitive closure of `requirements.txt` without the host-only tools | the Docker image |
| `requirements-full-lock.txt` | **full**: 206 packages, the host environment | rebuilding the host environment |

The runtime closure was validated by computing it from `requirements.txt` alone and comparing it with the lock file
in git: identical on all 111 packages except the `redis` upgrade. Tests keep Prefect and Evidently out of the image
lock, require identical versions in both files, and reject development builds.

### Risks
- **Evidently** needs a compatibility shim to import (see above) and is heavy on wide data, so it is used only for
  reports on samples, never for alerts.
- **Very few labels on PaySim:** the model is perfect there, so performance tracking on PaySim has almost nothing to
  measure. The meaningful runs are on IEEE-CIS.
- **Simulated labels** are not real chargebacks. Nothing in Phase 7 says how well this works on real fraud.
- **Time span:** random delays up to 30 days mean the last month of each dataset has few matured labels; the
  monitoring windows are chosen with that in mind.
### Example workflow *(steps 1 to 3 work today; the rest is illustrative)*
```powershell
# 1. replay a stretch of traffic; labels are held back
python -m riskstream.cli replay --dataset paysim --from-step <next> --steps 24 --rate 100 --barrier

# 2. the labels arrive later, with random delays (works today; seed and delays are in configs/labels.yaml)
python -m riskstream.cli send-labels --dataset paysim --dry-run                 # plan only: counts by reason, delay statistics
python -m riskstream.cli send-labels --dataset paysim                           # send everything known by the latest scored step
python -m riskstream.cli send-labels --dataset paysim --as-of-step 640           # move the simulated clock; only new labels are created

# 3. look at real performance on matured payments (works today), and at drift (planned)
python -m riskstream.cli monitor-performance --dataset ieee_cis --bundle models/candidates/<bundle> --policy models/policies/<bundle>/<policy>.json
python -m riskstream.cli monitor-performance --dataset ieee_cis --maturity-hours 240      # shorter maturity: shows the late-label bias
python -m riskstream.cli drift-report --current val test --window-days 7

# 4. a drift alert fires, or the schedule triggers: retrain and compare (planned)
python -m riskstream.cli run-flow retrain --dataset ieee_cis --as-of-day 182 --mlflow-uri sqlite:///mlflow.db   # works today
python -m riskstream.cli register-champion                  # once: the baseline gets the MLflow alias `champion`
python -m riskstream.cli compare-models                     # both models on a matured window; records model_evaluations

# 5. promote only if the rule passes, with a human approval (planned)
python -m riskstream.cli promote-model --challenger <new> --approved-by kaushik
```
What you would see: a Grafana panel of precision and recall by week, a drift report with the drifted
features listed, a `model_evaluations` row (`passed: true or false`, with the numbers), and the registry
alias `champion` moving only when the rule passes.

---

## Phase 7.5: Unified transaction lifecycle

**7.5.1 complete.** [Architecture and feature audit](docs/phase_7_5_1.md) and
[reproducible probe](scripts/audit_ieee_serving.py). Historical IEEE-CIS events can supply the
upstream fields needed to reproduce the champion's predictions in process. PaySim remains the
working online path.
The audit lists the remaining API, persistence, streaming, tracing, clock and monitoring checks.

**7.5.2 complete.** The API can load both model and policy pairs, expose independent artifact
status and inspect either model. Both use the same calibrated scoring and policy method.
The [runtime configuration](docs/api.md#dataset-model-runtimes-phase-752) is opt-in for IEEE-CIS.
Local FastAPI TestClient checks loaded both saved candidates (34 and 407 features), then verified
isolation with a missing PaySim bundle path and a separately altered copy of the IEEE encoders.
The shared scoring probe passed again.

**7.5.3 complete** — [Online feature projection](src/riskstream/features/ieee_online.py) uses scalar
lookups prepared at startup for the no_behavior model. The [tests](tests/feature_parity/test_ieee_online.py)
compare this implementation with the offline Polars pipeline on generated splits. The
[audit script](scripts/audit_ieee_serving.py) now checks the full local validation split in
bounded chunks. It requires the same trusted IEEE artifacts as the original audit.

On 12 December 2026, all 83,654 validation rows round-tripped through JSON. All 34,047,178
feature values matched, including missing positions. Batch probability difference was zero
and decisions matched (80,130 approve, 1,849 review, 1,675 decline). Ten individual score calls
per decision also matched. Largest compact payload including ID was 4,960 bytes before scenario
metadata. Transformation alone took 0.206 / 0.473 / 0.698 ms at p50 / p95 / p99 on the laptop.
Peak process memory was 305.5 MB through runtime startup and 372.8 MB through the entire audit.
138 targeted tests passed across feature parity, IEEE unit tests and API tests.

**7.5.4 complete.** [Authenticated HTTP replay](docs/api.md#ieee-cis-http-replay) exposes
field discovery and stateless scoring. On 12 December 2026 a local Uvicorn server scored
the first 512 validation rows via one sequential HTTPX client. All probabilities matched
the offline reference within 1e-12 and all decisions matched (491 approve, 12 review,
9 decline). Client p50/p95/p99 were 7.20/10.23/12.16 ms. Largest sampled request body
was 4,701 bytes with scenario ID demo. This timing excludes database writes and streaming.
123 API and feature parity tests passed.

**7.5.5 complete.** [ADR 0019](docs/decisions/0019-ieee-replay-persistence.md) covers the
scenario-scoped ledger, migration 0004, retry arbitration and outbox. The local PostgreSQL
database is at 0004. The new scored topic has six partitions. On 12 December 2026,
148 tests passed across API, PostgreSQL, storage and streaming logic. A separate FastAPI
TestClient run against disposable PostgreSQL upgraded a database with a legacy PaySim row,
verified 128 real validation payments against the offline reference and fetched each detail.
Six simultaneous identical calls yielded one 201 and five 200 responses. Reusing a payment
in another scenario produced 129 scores and 129 outbox rows in total, with the legacy row intact.
The temporary database was removed.

**7.5.6 complete.** [Scenario replay commands](docs/streaming.md#ieee-cis-scenario-replay) and
[live test](tests/integration/test_ieee_pipeline.py). On 12 December 2026, 512 historical validation
payments traversed isolated Redpanda topics, a scoring worker, a loopback Uvicorn API, disposable
PostgreSQL and the outbox relay. All 208,384 stored feature values matched. All 512 consumed
results matched offline probabilities within 1e-12 and decisions exactly. One additional
duplicate reused the stored result and one malformed event reached the DLQ. The targeted
streaming and API regression run passed 84 tests.

**7.5.7 complete.** The [reader timeline](docs/api.md#ieee-cis-timeline) links the replay
delivery, scoring stages, durable decision, retries and scored event by scenario and payment.
The live pipeline test checks the first payment's two deliveries against one published outcome.

**7.5.8 complete.** [Scenario clock and delayed outcomes](docs/api.md#ieee-cis-scenario-clock).
Migration 0005 separates simulation time and observed outcomes from immutable predictions.
The scenario clock verifies the complete canonical replay range before releasing labels.
On 13 December 2026 the 512-payment replay exercised an incomplete range, initial release,
90 simulated days, an identical retry and rejection of a backwards jump.

**7.5.9 complete.** [Scenario monitoring](docs/api.md#ieee-cis-scenario-monitoring) reads
clock-verified PostgreSQL decisions and released observations. Migration 0006 records
ordered cohort membership and the scoring policy's review limit. The 1,024-payment
validation replay checked disjoint drift windows, label coverage, 720-hour maturity,
observed metrics and cost against the offline calculation after 90 simulated days.
Retraining remains offline.

**7.5.10 complete.** [Reproducible exit checks](docs/phase_7_5_10.md) through Uvicorn,
PostgreSQL and Redpanda on two 1,024-payment windows. All 833,536 feature values and
2,048 decisions matched offline references. A new API instance recovered the same clock,
report and released timeline. PaySim parity and injected Redis failure checks passed.
The next rollout phase still requires an eligible candidate.

## Phase 8: Safe model rollout

### Goal
Replace the live model, or its decision policy, without risking real payments: try it silently first, then on a
small share of traffic, and be able to undo it within minutes.

### Status
Implemented locally. See the [release and rollback runbook](docs/phase_8.md).
The current rejected IEEE challenger remains ineligible for canary. No release was
activated in the application database.

### Implementation

- Both serving paths can load a pinned challenger or resolve an MLflow alias to a
  local bundle. The baseline runs first. Shadow inference is asynchronous after commit.
- Per-dataset generations and audits record shadow, 1%, 5%, 25%, 100% and rollback.
  Promotion requires evidence, named approval and healthy paired decisions.
- PaySim predictions distinguish champion, shadow and canary. IEEE records preserve
  the served role and keep shadow observations in a separate audit stream.
- Paired reports compare agreement, decision mix, scores, workload and mature known
  outcomes. Grafana and Prometheus cover release health and automatic reversions.
- Deterministic routing and stored retries preserve payment identity. Candidate errors,
  inference timeouts, review capacity and score shift can return traffic to baseline.
- The expected-cost policy from ADR 0006 can run through the same gates. The IEEE
  rehearsal exceeded queue capacity and was refused. Approved test fixtures verified
  canary progression and rollback independently of the rejected candidate.

### Handed to the console and Phase 9

Measure sustained latency, queue loss, database contention and peak two-model memory
under load. Check mixed replicas and recovery from a process crash. The 768 MB API
container budget remains a capacity question. The [Phase 7.5 measurements](docs/phase_7_5_10.md)
are single-model evidence only.

---

## Phase 8.5: Interactive RiskStream Operations Console

### Goal

Let a reviewer follow a payment from ingestion to outcome, change a proposed policy,
and inspect the operational and deployment consequences in the same console.

### Status

**8.5.1 complete.** See the [requirements, architecture and acceptance tests](docs/phase_8_5_1.md)
and [offline prototype](docs/console/prototype.html). Open the HTML locally for the
four-step rehearsal. It stays separate from the live console.

**8.5.2 complete.** [Live replay controls](docs/phase_8_5_2.md) include browser pairing,
replay jobs, pause, resume, durable checkpoints and a resumable event stream.
Migration 0008 and the local runner support IEEE-CIS replay.

**8.5.3 complete.** The [operations command centre](docs/phase_8_5_3.md) adds
scenario totals, live pipeline progress, a risk histogram, a decision inspector and health checks.

**8.5.4 complete.** The [transaction simulator](docs/phase_8_5_4.md) previews canonical
IEEE-CIS rows, replays one payment or a batch, demonstrates duplicate handling and
scores custom PaySim payments separately.

**8.5.5 complete.** The [transaction lifecycle](docs/phase_8_5_5.md) joins producer checkpoints,
scoring traces, accepted retries, relay status and released outcomes for one IEEE-CIS payment.

**8.5.6 complete.** [Decision explanations](docs/phase_8_5_6.md) verify the original
IEEE-CIS score, show signed TreeSHAP contributions and explain the stored policy action.

**8.5.7 complete.** The [interactive policy lab](docs/phase_8_5_7.md) compares a pinned
payment and a fixed cohort under alternative thresholds, staffing and review cost assumptions.

**8.5.8 complete.** The [investigation queue](docs/phase_8_5_8.md) covers every
committed IEEE-CIS REVIEW in the selected console scenario. Named analysts can
claim, annotate, release, resolve and reopen cases with revision checks.

**8.5.9 complete.** The [interactive simulation clock](docs/phase_8_5_9.md)
advances verified scenarios and compares resolved cases with released outcomes.

**8.5.10 complete.** [Performance monitoring](docs/phase_8_5_10.md) shows
release coverage, maturity, observed precision and recall, costs and weekly
results for the selected serving cohort.

**8.5.11 complete.** [Drift monitoring](docs/phase_8_5_11.md) compares two
500-payment windows and distinguishes distribution changes from historical
offline training results.

**8.5.12 complete.** [Model release and governance](docs/phase_8_5_12.md)
shows deployment generations, paired decisions, offline evaluation gates and
an isolated recording of shadow testing, a canary and rollback.

**8.5.13 complete.** [Guided demonstration mode](docs/phase_8_5_13.md)
links the original payment, cohort metrics and model governance in twelve
presenter-controlled steps. A recorded walkthrough runs offline.

**8.5.14 complete.** [Console integration validation](docs/phase_8_5_14.md)
checks browser navigation, permissions, motion preferences, reconnect,
workspace isolation and offline recovery. Phase 9 will measure sustained load,
failure recovery and capacity across concurrent sessions.

---

## Phase 9: Load, scale and failure testing

### Goal
Replace "it was fast at low rates" with measured limits, and find out what breaks first.

### Status
**In progress: 9.1–9.4 done.** At 5 req/s, PaySim p95 78.8 ms and IEEE-CIS p95 68.4 ms (pooled over three
5-minute runs each), 0 lost and 0 duplicate decisions. [9.6 streaming validation](docs/phase_9_6.md) covered one-minute runs. [9.7 console measurements](docs/phase_9_7.md) confirmed two successful bursts through 10 viewers and a 16-stream limit. [9.8 stress and spike testing](docs/phase_9_8.md) measured a 60-second overload and two minutes of recovery. The full run is pending due to host paging. [9.9 recovery checks](docs/phase_9_9.md) drained the worker backlog in under 21 seconds twice. [9.10 rollout overhead](docs/phase_9_10.md) measured shadow, policy canary, rollback and on-demand explanations. Next is 9.11 containerized deployment benchmarking. Plan, decisions, provisional targets and stop rule:
[docs/phase_9.md](docs/phase_9.md), [configs/load.yaml](configs/load.yaml). All earlier checks passed on
15 December 2026 before any Phase 9 code.

### Built on
Phase 8 (the full serving setup, with two models), Phase 6 (alerts and dashboards to observe the tests), Phase 5
(Compose, which can run several API copies), and Phase 4 (consumers that scale up to the 6 partitions).

### What will be built
- **Console tests** cover concurrent viewers, event delivery delay, reconnect bursts, browser memory and rendering.
- **Load tests** (k6 or Locust): steady load, ramp, spike and a long soak, measuring p50, p95 and p99 latency,
  throughput, error rate and the point where the service saturates.
- **Bottleneck analysis:** which resource limits it first (CPU, the database pool, PostgreSQL writes, Redis, the
  consumer), using the dashboards already built.
- **Scaling experiments:** one, two and three API copies behind a load balancer; consumers up to the partition
  count; database connection pooling; and what the idempotency rules do across copies.
- **Failure injection:** kill or pause each dependency, add latency, send poison messages, fill the disk, restart
  during load. For each, record what the alerts did and whether the runbook worked.
- **SLOs and thresholds from measurements:** today's alert thresholds come from low-rate measurements; they are
  re-set from the results.
- **A capacity report:** measured numbers, the bottleneck list, and a sizing guide.

### Handed to the next phase
Capacity numbers, SLOs, a failure catalogue and a sizing guide for the cloud setup.

### Left for the next phase
Running it somewhere other than one laptop.

### Risks and open decisions
Results describe this laptop only (a limited Docker VM). They are extrapolated to the cloud with care and labeled
as estimates, not claims.

### Example workflow *(illustrative)*
```powershell
k6 run load\score_ramp.js --vus 50 --duration 10m                  # (planned) ramp to saturation
docker compose --profile app up -d --scale api=3                   # (planned setup with a load balancer)
docker stop riskstream-redis-1                                     # inject a failure during the test
python scripts\capacity_report.py                                  # (planned) numbers into reports/load_testing/
```
What you would see: a latency-versus-throughput curve with the knee marked, the alerts that fired during the
failure, and a table "failure, detection time, behaviour, runbook worked".

---

## Phase 10: Cloud-ready Terraform, not deployed

### Goal
Describe the whole system as code so that it *could* be created, reviewed and destroyed in the cloud, without
paying for or running anything there. The project is **cloud-ready, not cloud-deployed.**

### Status
Planned. **Decision (you, because of cost): nothing is deployed to AWS.** No AWS account, credentials or resources
are used, and `terraform apply` is never run. The deliverables are:
- Terraform code that passes `terraform init -backend=false` and `terraform validate` (these need no credentials;
  `terraform plan` needs them, so it is not part of this phase);
- a cost estimate, written from AWS's published prices and labelled as an estimate;
- an architecture diagram;
- a deploy and destroy runbook, written but never executed.

### Built on
Phase 9 (the capacity numbers and the sizing guide), Phase 5 (the container image and the service layout), Phase 6
(metrics and alerts), and the Phase 3 database roles.

### What will be built
- **Terraform modules**, typical choices rather than decisions: a network with private subnets, a container
  registry, container hosting (ECS on Fargate or EKS), a managed PostgreSQL (RDS), a managed Redis (ElastiCache),
  a Kafka-compatible broker (managed Kafka, or a single Redpanda instance to control cost), object storage for
  model files, a secrets store, a load balancer, and IAM with least privilege.
- **Monitoring in the cloud:** managed Prometheus and Grafana, or the same tools hosted.
- **Cost controls:** a cost estimate, a budget alert defined in code, a small footprint, and a teardown step in the
  runbook.
- **Environments:** a minimal one, defined with variables.
- **Honest limits:** the code is checked for syntax and internal consistency only. It has never created a real
  resource, so it may still fail at apply time (permissions, quotas, service limits, wrong sizes).

### Handed to the next phase
Terraform code that Phase 11 validates in CI (`terraform validate`, no credentials).

### Left for the next phase
Automation: CI checks the code; nothing is deployed.

### Risks and open decisions
- **Cost:** managed Kafka and databases are not cheap for a learner; choices are made together with a number.
- **Data:** PaySim and IEEE-CIS stay out of version control; IEEE-CIS is Kaggle competition data and must not be
  redistributed.
- **Decided:** do not deploy (cost). If you ever change this, it needs a new explicit approval, a budget and a
  `terraform plan` you have read first.

### Example workflow *(illustrative)*
```powershell
cd infrastructure\terraform\envs\demo                       # (planned)
terraform init -backend=false                               # no credentials, no state in the cloud
terraform validate                                          # checks the code is well formed
# NEVER run: terraform apply
```
What you would see: `Success! The configuration is valid.` The runbook documents the apply and destroy commands
for a future reader, but they are not run here.

---

## Phase 11: CI/CD on GitHub Actions and hardening

### Goal
Make every change prove itself automatically on GitHub Actions, without any AWS account, and close the security
gaps that a laptop project can ignore.

### Status
Planned. The deploy step is **written but manual and disabled** (it runs only if someone triggers it by hand and
supplies cloud credentials, which this project does not have). The pipeline checks and builds; it does not deploy.

### Built on
Everything before it: the test suite (275 tests), promtool tests, dashboard checks, the container image, the
Terraform from Phase 10, and the rollout and rollback mechanism from Phase 8.

### What will be built
- **Continuous integration** on every pull request: lint, unit and API tests, integration tests with service
  containers, promtool alert tests, dashboard and config checks, image build, vulnerability scan, dependency audit
  and `terraform validate`.
- **Delivery, written but not run:** a manual-trigger (`workflow_dispatch`), disabled deploy job that would push the
  image, deploy to staging, smoke test, and use the canary and rollback from Phase 8 with a human approval for
  production. It is not exercised, so it is unproven.
- **Credentials:** none needed by CI. The disabled deploy job is written for federated identity (no long-lived
  keys), and secrets would live in a secrets store.
- **Model artifact safety:** model bundles are pickles, so loading them must be restricted to trusted, checksummed
  storage; bundles get signed or hash-verified.
- **Hardening review:** a threat model, API key rotation, database role review, rate limiting at the edge, and a
  backup and restore drill for PostgreSQL.
- **Final documentation:** architecture overview, runbooks, and the final report.

### Handed to the next phase
There is no next phase. The output is the finished system and its documentation.

### Left for later
Ideas outside the plan: serving IEEE-CIS online, graph features, reason codes for each decision, a fairness study
with the BAF dataset, and a benchmark on the Credit Card dataset.

### Example workflow *(illustrative)*
```text
git push origin feature/new-threshold
  -> CI on GitHub Actions: ruff, tests, promtool, dashboards, image build, scan, terraform validate  (all must pass)
  -> merge to main
  -> deploy job: disabled, manual trigger only (not run in this project)
```
What you would see: a pull request with a list of green checks. No deployment happens.

---

# Part D: The finished project, end to end

This is the story of the complete system. It has two halves: what **works today** (so you can run it now), and
what the **finished system** adds (Phases 7 to 11, illustrative).

## D1. What you can demonstrate today

Run these in order. Each step says what to say about it.

| Step | Command | What it shows |
|---|---|---|
| 1 | `docker compose --profile app --profile observability --profile mlflow up -d` | the whole stack starts from one command (12 containers) |
| 2 | open http://127.0.0.1:8000/docs | the API contract: scoring, labels, health, metrics |
| 3 | `python -m riskstream.cli history-status --dataset paysim` | the database holds 6.24M historical rows and knows the next step to replay |
| 4 | `python -m riskstream.cli replay --dataset paysim --from-step <next> --steps 2 --rate 100 --barrier` | a live stream of real PaySim payments is scored one by one |
| 5 | open Grafana (folder RiskStream) | traffic, a 40 ms p95, decisions, the stream pipeline, review share against its limit |
| 6 | `python -m riskstream.cli stream-status` | outbox backlog 0, consumer lag 0, Redis verdict "usable" |
| 7 | `python -m riskstream.cli verify-predictions --dataset paysim --from-step <next> --to-step <next+1>` | the features the API used equal the offline features: 0 mismatches |
| 8 | `docker pause riskstream-redis-1`, then replay a little | Redis is down, every payment still gets a decision (PostgreSQL fallback), `RedisDown` fires |
| 9 | `docker unpause riskstream-redis-1` | recovery without a restart |
| 10 | open `docs/ieee_cis.md` and `reports/model_evaluation/` | the honest model story: 0.9999 on the simulator, 0.62 without the artifact, 0.556 on real data |

**What to say about the model.** "On PaySim the model is nearly perfect because the simulator leaves a tell: in
98% of fraud the amount equals the sender's whole balance. Remove that and it drops to 0.62. So I also trained on
real e-commerce data (IEEE-CIS), where the honest number is 0.556 PR-AUC, with sourced costs and a review-queue
limit I can defend."

## D1b. Demo options without a cloud deployment

Because the project is cloud-ready but not cloud-deployed, it is shown in these ways:

1. **Recorded walkthrough** of the scripted local demo in D1 above (stack up, replay, Grafana, Redis pause and
   recovery). This is the main option and costs nothing.
2. **README with screenshots and measured numbers** (dashboards, test counts, latency, evaluation results), each
   number tied to the report or command that produced it.
3. **Interactive RiskStream Operations Console** in Phase 8.5, the planned primary capstone experience.
   The [planning prototype](docs/console/prototype.html) runs locally with offline data.
4. **Optional time-boxed VPS or Docker Compose demo:** the same Compose stack on one rented server for a few hours,
   then deleted. It is optional, costs a small amount, and is not required.

**Honest limits.** There is no proof of a run on a managed cloud service, and the Terraform has never been applied.
Capacity and latency numbers (for example the 40 ms p95) were measured on one laptop with 5.9 GB of RAM and
are laptop-only; they do not predict cloud capacity. Say so when presenting.

## D2. A week in the finished system *(illustrative)*

This follows one payment, then one model through its life. Times are simulated.

```mermaid
sequenceDiagram
    participant C as Customer
    participant PS as Payment system
    participant API as RiskStream API
    participant DB as PostgreSQL
    participant ST as Stream + Redis
    participant MON as Monitoring (Phases 6, 7)
    participant ML as Retrain + registry (Phase 7)
    participant REL as Release (Phase 8)
    C->>PS: pays 4,500
    PS->>API: POST /v1/score
    API->>ST: read account history (Redis)
    API->>API: features, model, calibration, policy
    API->>DB: save decision + event (one transaction)
    API-->>PS: REVIEW, in about 40 ms
    DB->>ST: outbox -> topic -> Redis (about 1 s)
    Note over C,API: Day 9: the chargeback arrives
    PS->>API: POST /v1/labels (is_fraud = true)
    API->>DB: label stored, linked to the prediction
    MON->>DB: performance on matured payments
    MON->>MON: week 3: drift detected, precision falling
    MON->>ML: trigger retrain
    ML->>ML: train, calibrate, tune policy, register challenger
    ML->>ML: champion vs challenger on the same matured data
    ML->>REL: challenger passes the promotion rule, you approve
    REL->>API: shadow -> canary 5% -> 25% -> 100%
    MON-->>REL: guardrails green (or automatic rollback)
```

### The same story in steps

| # | When | What happens | Phase that makes it possible |
|---|---|---|---|
| 1 | Monday 10:30 | A customer pays 4,500 by transfer. The payment system sends it to `POST /v1/score` with its API key. | 3 |
| 2 | +5 ms | The API checks the key and size, finds the transaction id is new, and reads the destination account's last 24 hours and 7 days of activity from Redis. | 3, 4 |
| 3 | +25 ms | Features are derived with the same formulas used in training; the model gives a probability; the calibrator turns it into a real probability; the policy compares it with the cutoffs. | 2, 3 |
| 4 | +35 ms | The decision, the features used and an event are saved in one transaction. The answer is returned: **REVIEW**. If the database were down, the API would return 503 and no decision. | 3 |
| 5 | +1 s | The relay publishes the event; the consumer updates the account's history in Redis. The next payment from this account sees this one. | 4 |
| 6 | Monday to Friday | Prometheus watches everything. If Redis dies, scoring continues from PostgreSQL and `RedisDown` fires with a runbook. If the review queue passes its limit, `ReviewQueueOverCapacity` fires. | 5, 6 |
| 7 | The following Wednesday | An analyst confirms the payment was fraud; the chargeback system sends `POST /v1/labels`. The label is stored once and linked to the original prediction. | 3, 7 |
| 8 | Weekly | Performance is computed only for payments whose labels have matured, so recent weeks are not flattered. | 7 |
| 9 | Week 3 | Drift monitoring shows several features and the score distribution have moved; precision on matured payments is falling. An alert fires. | 7 |
| 10 | Same day | A retraining flow builds features from the latest matured window, trains, calibrates, tunes the policy, evaluates, and registers a challenger in MLflow. | 7 |
| 11 | Same day | The challenger is compared with the live model on the same matured data. Its PR-AUC gain has a confidence interval above zero, its cost is lower and its review queue stays inside the limit, so it passes. You approve the promotion. | 7 |
| 12 | Next day | The challenger scores real traffic in the background (shadow) and its decisions are only recorded. Agreement with the live model and the would-be queue are reviewed. | 8 |
| 13 | Following days | The challenger decides 5%, then 25%, then 100% of traffic. If error rate, latency, queue share or score distribution leaves its limits, the system rolls back automatically. | 8 |
| 14 | Before launch | Load tests found the saturation point and the first bottleneck; failure injection confirmed every alert and runbook. The SLOs and alert thresholds come from those measurements. | 9 |
| 15 | Cloud readiness | The cloud version is described in Terraform that passes `terraform validate`, with a cost estimate, an architecture diagram and a deploy/destroy runbook. It is never applied, so no cloud run exists. | 10 |
| 16 | Every change | A pull request runs lint, tests, alert tests, dashboard checks, an image build and security scans on GitHub Actions, without AWS. A deploy step is written but manual and disabled. Secrets and model files are protected. | 11 |

### The one-paragraph summary
RiskStream receives a payment, answers APPROVE, REVIEW or DECLINE in about 40 ms using point-in-time features and
a calibrated, cost-tuned model, and records every decision in a way that cannot lose or duplicate it. A stream
keeps account history fresh; monitoring and runbooks keep it healthy. Delayed labels measure how good it really
is, drift detection and retraining keep it current, and a champion-challenger process with shadow, canary and
rollback replaces the model without risk. Load and failure tests set its limits, Terraform describes a cloud
version (validated, never deployed), and an automated pipeline checks each change. It is built on a simulator and one real anonymized
dataset, and says so wherever it reports a number.

---

# Appendix: where things are

## Key documents
| Document | Contents |
|---|---|
| `README.md` | setup, running the pipeline, results, roadmap, limitations |
| `workflow.md` | how the deployed system works, with diagrams |
| `docs/ml_pipeline.md` | Phases 1 and 2 in detail |
| `docs/api.md` | endpoints, errors, metrics |
| `docs/streaming.md` | Phase 4: delivery guarantees, failure handling |
| `docs/local_environment.md` | Phase 5: containers, memory, URLs |
| `docs/monitoring.md`, `docs/incident_runbooks.md` | Phase 6: metrics, alerts, dashboards, what to do |
| `docs/ieee_cis.md` | the second dataset, features, costs, queue |
| `docs/decisions/` | 13 architecture decision records, in order |
| `notes.md` | a running log of what changed, why, and how it was fixed |

## Commands by purpose
| Purpose | Command |
|---|---|
| prepare data | `python -m riskstream.cli prepare-data --dataset paysim` (or `synthetic`, `ieee_cis`) |
| features | `python -m riskstream.cli build-features --dataset <name>` |
| train | `python -m riskstream.cli train --dataset <name>` |
| decision policy | `python -m riskstream.cli tune-policy --dataset <name>` |
| database | `db-upgrade`, `seed-history`, `history-status`, `delete-scored --from-step N --yes` |
| API | `create-api-key --name N --roles scorer,reader,labeler`, `serve` |
| streaming | `topics-create`, `online-bootstrap`, `run-relay`, `run-feature-consumer`, `run-scoring-worker` |
| simulate traffic | `replay --dataset paysim --from-step N --steps K --rate R --barrier` |
| inspect | `stream-status`, `dlq-inspect`, `dlq-replay`, `check-online-store`, `verify-predictions`, `check-serving-parity` |
| monitoring | `python scripts/check_dashboards.py`, `python scripts/build_dashboards.py --check` |
| tests | `python -m pytest tests -q` |

## Test layers
| Layer | What it proves |
|---|---|
| `tests/unit` | validation, splitting, IEEE-CIS pipeline, cost assumptions, dashboard and alert configuration |
| `tests/feature_parity` | point-in-time rules, no future leakage, offline equals online |
| `tests/model` | metrics, calibration, bundles, end-to-end training (test read once) |
| `tests/api` | scoring, idempotency, auth, fallback, metrics |
| `tests/streaming` | relay, consumer, online-store logic, failures |
| `tests/integration` | PostgreSQL, Redis and Redpanda together (needs the services running) |
| promtool (`infrastructure/prometheus/tests`) | every alert fires and stays quiet when it should |
