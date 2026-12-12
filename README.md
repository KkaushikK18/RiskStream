# RiskStream

Real-time fraud detection and risk scoring platform built with traditional
machine learning. The goal is the full lifecycle of a production ML system:
data pipeline, point-in-time features, model development, serving,
streaming, monitoring, retraining and safe deployment.

**Status:** Phases 0–8 are implemented locally. Serving remains on the baseline. The [lifecycle validation](docs/phase_7_5_10.md)
covers two historical IEEE-CIS windows and PaySim regressions. The API can now [load and inspect both models](docs/api.md#dataset-model-runtimes-phase-752).
Both datasets support HTTP scoring, persistent history and streaming.
[IEEE-CIS replay](docs/streaming.md#ieee-cis-scenario-replay) is scoped by scenario.
See the [local environment](docs/local_environment.md) and [roadmap](#roadmap).

> Data note: PaySim is a simulation of mobile-money transactions, and the
> project's synthetic generator is simpler still. No result here describes
> performance on real payment fraud.

## Contents

- [What exists today](#what-exists-today)
- [Setup](#setup)
- [Running the pipeline](#running-the-pipeline)
- [Scoring API (Phase 3)](#scoring-api-phase-3)
- [Datasets](#datasets)
- [Methodology](#methodology)
- [Results](#results)
- [Tests](#tests)
- [Project layout](#project-layout)
- [Roadmap](#roadmap)
- [Limitations](#limitations)

## What exists today

```mermaid
flowchart LR
    A[PaySim CSV / synthetic generator] --> B[adapter + validation]
    B --> C[EDA reports]
    B --> D[chronological split]
    B --> E[point-in-time features]
    D --> E
    E --> F[tune / calibrate / threshold on validation]
    F --> G[test once]
    G --> H[versioned model bundle]
    F -.-> M[(MLflow)]
```

| component | module |
|---|---|
| configuration (env + YAML) and structured logging | `riskstream.config`, `riskstream.logging_config` |
| canonical schema and dataset adapters | `riskstream.data.schema`, `riskstream.data.adapters` |
| validation with quarantine of bad rows | `riskstream.data.validation`, `riskstream.data.ingestion` |
| deterministic synthetic generator | `riskstream.data.synthetic_generator` |
| EDA report pipeline | `riskstream.data.eda` |
| chronological split | `riskstream.data.splitting` |
| feature registry, offline/online computation, parity | `riskstream.features` |
| estimators, metrics, calibration, cost policy, artifacts | `riskstream.models` |
| tuning and training pipeline with MLflow | `riskstream.training` |
| CLI | `riskstream.cli` |

Details: [docs/ml_pipeline.md](docs/ml_pipeline.md),
[docs/data_dictionary.md](docs/data_dictionary.md),
[docs/decisions/](docs/decisions/).

## Setup

Requirements: Python 3.11+ (developed on 3.14.3, Windows 11). Docker is not
needed yet.

```powershell
python -m venv venv
venv\Scripts\activate                      # macOS/Linux: source venv/bin/activate
python -m pip install -r requirements.txt  # or requirements-lock.txt for exact versions
python -m pip install -e . --no-deps       # makes `riskstream` importable
copy .env.example .env                     # macOS/Linux: cp .env.example .env
```

Environment variables (`.env`): `ENVIRONMENT`, `LOG_LEVEL`, `LOG_FORMAT`
(`text` or `json`), `RANDOM_SEED`, optional `MLFLOW_TRACKING_URI` (default:
`sqlite:///mlflow.db` in the project root). Pipeline settings live in
`configs/*.yaml`.

On Windows, set `$env:PYTHONIOENCODING="utf-8"` if a console shows encoding
errors when printing tables.

## Running the pipeline

Synthetic path (no download, under a minute):

```powershell
python -m riskstream.cli generate-synthetic
python -m riskstream.cli prepare-data --dataset synthetic
python -m riskstream.cli build-features --dataset synthetic
python -m riskstream.cli train --dataset synthetic --n-trials 1
```

PaySim path:

```powershell
python -m riskstream.cli prepare-data --dataset paysim    # ~42 s
python -m riskstream.cli build-features --dataset paysim  # ~36 s
python -m riskstream.cli train --dataset paysim           # ~17 min
python -m riskstream.cli tune-policy --dataset paysim     # ~10 s, thresholds only
python -m mlflow ui --backend-store-uri sqlite:///mlflow.db
```

Times were measured on an AMD Ryzen 5 3550H laptop (8 threads, 5.9 GB RAM).

Outputs:

| path | content |
|---|---|
| `data/interim/<ds>/` | validated canonical Parquet, rejected rows, manifest with raw SHA-256 |
| `reports/eda/<ds>/` | `validation_report.md`, `eda_summary.md`, `eda_report.json`, figures |
| `data/processed/<ds>/splits/` | `train/val/test.parquet`, `split_summary.json` |
| `data/processed/<ds>/features/v1.0.0/` | feature tables, `feature_schema.json`, `feature_manifest.json` |
| `reports/model_evaluation/<run>/` | `report.md`, `results.json`, PR, calibration and importance plots |
| `models/candidates/<run>-<model>/` | model bundle |

## Scoring API (Phase 3)

FastAPI service that loads one explicit model bundle and decision policy at
startup. For each transaction it reads the account's history from PostgreSQL
and computes features with the same code as training. It returns
APPROVE/REVIEW/DECLINE and stores the transaction, prediction and an outbox
event in one database transaction. Endpoint reference: [docs/api.md](docs/api.md).
Design decisions: [ADR 0007](docs/decisions/0007-inference-service-design.md).

```powershell
# 1. PostgreSQL on localhost:5433 (fill the three passwords in .env first)
docker compose up -d postgres

# 2. schema, and history so behavioral features match training conditions
python -m riskstream.cli db-upgrade
python -m riskstream.cli seed-history --dataset paysim --until-step 595

# 3. an API key, and the model + policy to serve (set MODEL_BUNDLE_PATH, POLICY_PATH, API_KEYS in .env)
python -m riskstream.cli create-api-key --name demo --roles scorer,reader,labeler

# 4. run
python -m riskstream.cli serve          # http://127.0.0.1:8000/docs
```

Verify and demo (both start at the hour after the stored history):

```powershell
python -m riskstream.cli history-status --dataset paysim        # latest step, gaps vs. dataset
python -m riskstream.cli check-serving-parity --dataset paysim --steps 2   # rolled back; repeatable
python scripts/demo_api.py                                       # plays the next hour over HTTP (kept)
```

* `check-serving-parity` scores real PaySim rows through the service and
  compares every feature and probability with the offline pipeline. It runs in
  one database transaction that is rolled back, so it leaves the database
  unchanged and can be repeated. Pass `--commit` to keep the rows.
* `scripts/demo_api.py` scores every transaction of the next simulated hour,
  with real ids and in event order, so each request sees exactly the history
  the model trained with. It refuses to run if the stored history has gaps.
* `delete-scored --from-step N --yes` (owner role, audited) removes
  API-scored rows from step N onward. Backfilled history is never deleted.

Use `127.0.0.1`, not `localhost`, in database URLs on Windows: `localhost`
tries IPv6 first and added about 5 s to every connection to the Docker
PostgreSQL.

### Measured locally (2026-11-21)

Machine: Ryzen 5 3550H laptop, 5.9 GB RAM, Docker Desktop with 2.8 GB,
PostgreSQL 16 container capped at 768 MB, one API process. These are
single-client numbers, not load-test results (Phase 9).

| check | result |
|---|---|
| tests (`pytest tests`, incl. 4 PostgreSQL integration tests) | 130 passed |
| history backfill, steps 1-595 | 6,244,474 rows in 647 s; table 1.0 GB + indexes 0.8 GB |
| serving parity, steps 596-597 | 11,805 transactions through the real scoring path; 401,370 feature values compared, 0 mismatches (max difference 1.5e-5, float32 rounding); probabilities and decisions identical for all rows |
| per-request time, parity run (in process) | p50 31 ms, p95 39 ms, p99 49 ms. Stored breakdown: feature lookup + derivation p50 11.6 ms, model p50 1.6 ms; the rest is the idempotency check and the write transaction |
| serving parity, steps 598-599, rolled back, run twice | 2,750 transactions each run, 0 mismatches, identical probabilities; database row counts unchanged after both runs |
| HTTP demo, step 598 (934 transactions, one client) | 930 APPROVE, 4 DECLINE; the 4 declines are the hour's 4 fraud rows; client-side p50 39 ms, p95 89 ms, p99 124 ms |

## Monitoring (Phase 6)

`docker compose --profile app --profile observability up -d` starts Prometheus (with 23
alert rules, unit-tested with promtool), Redis and PostgreSQL exporters, and Grafana with
three generated dashboards: API & Infrastructure, Streaming & Online Features, Model Serving.
Every alert links to a section of [docs/incident_runbooks.md](docs/incident_runbooks.md).
`python scripts/check_dashboards.py` runs every panel query against the live Prometheus.
Details and measured results: [docs/monitoring.md](docs/monitoring.md).
`python -m riskstream.cli monitor-performance --dataset ieee_cis` reports weekly precision, recall and cost on
payments whose labels have matured, observed beside the dataset's truth (simulated labels; Phase 7 part 2).
`python -m riskstream.cli drift-report --current val test` reports feature and score drift per week against the
training data, with a control run (Phase 7 part 3).
`python -m riskstream.cli run-flow retrain --dataset ieee_cis --as-of-day 182 --mlflow-uri sqlite:///mlflow.db` runs
the Prefect retrain flow on the host (no server): it fits a challenger on matured days only, tunes its policy, and
registers it in MLflow under the alias `challenger`. It never changes the serving model (Phase 7 part 4).
`compare-models` scores champion and challenger on one matured window and applies the promotion rule in
`configs/promotion.yaml`, recording the result in `model_evaluations`. `promote-model --approved-by NAME` promotes only a
challenger that passed (Phase 7 part 5).

## Datasets

**PaySim** ([Kaggle](https://www.kaggle.com/datasets/ealaxi/paysim1)): download
`PS_20174392719_1491204439457_log.csv` (Kaggle login required) and place it at
`data/raw/paysim/`. The pipeline only reads that file. Verified properties:
6,362,620 rows, 0 missing values, 0 duplicate rows, 743 hourly steps,
8,213 fraud rows (0.1291%), fraud only in TRANSFER and CASH_OUT.

**Synthetic** (`riskstream.data.synthetic_generator`): seeded generator that
writes PaySim's raw format, so it goes through the same pipeline. Use it for
tests, CI and demos. Its fraud comes from a few hand-written rules, so model
scores on it mean nothing.

**IEEE-CIS** ([Kaggle competition](https://www.kaggle.com/competitions/ieee-fraud-detection)):
real, anonymized e-commerce card transactions. Place `train_transaction.csv` and
`train_identity.csv` in `data/raw/ieee-cis/` (the unlabelled `test_*` files are not
used). It has its own adapter, validation, features and model config, plus
[HTTP replay scoring](docs/api.md#ieee-cis-http-replay). Details: [docs/ieee_cis.md](docs/ieee_cis.md),
[ADR 0011](docs/decisions/0011-ieee-cis-offline-dataset.md).

```powershell
$env:MLFLOW_TRACKING_URI = "sqlite:///$($PWD -replace '\\','/')/mlflow.db"   # when the MLflow container is off
python -m riskstream.cli prepare-data   --dataset ieee_cis
python -m riskstream.cli build-features --dataset ieee_cis
python -m riskstream.cli train          --dataset ieee_cis   # ~56 min, peak 2.5 GB: stop Docker first
python -m riskstream.cli tune-policy    --dataset ieee_cis
```

## Methodology

* **Validation**: structural checks fail the dataset; row-level violations are
  quarantined to `rejected.parquet` with a reason; known PaySim balance
  inconsistencies are measured but not rejected.
* **Split**: by `step` at 595 and 669, putting about 80/10/10% of fraud cases
  in train/val/test. Row shares are 98.1/0.8/1.1% because PaySim's volume
  collapses late in the month ([ADR 0002](docs/decisions/0002-chronological-split-boundaries.md)).
* **Features** (34, version 1.0.0): transaction features, origin-balance
  features, and destination-account behavior over 24 h and 168 h windows,
  computed point-in-time from earlier hours only. One set of formulas serves
  both offline and online paths, checked by a parity test
  ([ADR 0003](docs/decisions/0003-point-in-time-features.md)).
* **Leakage**: post-transaction balances, the destination's balances and the
  simulator's `isFlaggedFraud` rule are excluded
  ([ADR 0004](docs/decisions/0004-leakage-exclusions-and-balance-ablation.md)).
* **Imbalance, calibration, thresholds**: training-only 10% undersampling of
  legitimate rows, tuned class weights, validation-fitted calibration, and
  APPROVE/REVIEW/DECLINE thresholds that minimize a configurable cost
  ([ADR 0005](docs/decisions/0005-imbalance-calibration-thresholds.md)).
* **Selection**: highest validation PR-AUC. The test set is read once, for the
  selected candidate.

## Results

First PaySim run, `reports/model_evaluation/20261120113918-paysim/report.md`:

| model | validation PR-AUC |
|---|---:|
| LightGBM (selected; test PR-AUC 1.0000) | 0.9999 |
| Logistic regression | 0.9997 |
| XGBoost | 0.9996 |
| Random forest | 0.9996 |
| Decision tree | 0.9988 |
| LightGBM without balance features (ablation) | 0.6222 |
| Isolation Forest (anomaly score) | 0.0268 |

On the test period the selected model flagged all 838 fraud rows, with 62
false positives among 67,688 legitimate rows.

These scores reflect a simulator artifact, not detection skill: in 97.82% of
PaySim fraud rows the amount equals the sender's entire balance, which almost
never happens for legitimate rows. Without balance features, PR-AUC falls to
0.62. See [docs/ml_pipeline.md](docs/ml_pipeline.md#how-to-read-these-numbers)
for this and other caveats.

Decision thresholds are tuned separately from the model with
`python -m riskstream.cli tune-policy --dataset paysim` (no retraining). With
the current cost assumptions, 0.11% of validation payments go to REVIEW and
1.62% are declined.

IEEE-CIS run (feature version `ieee-1.1.0`), `reports/model_evaluation/20261124083727-ieee_cis/report.md`:

| model | validation PR-AUC |
|---|---:|
| LightGBM without our history features (selected; **test PR-AUC 0.556**, ROC-AUC 0.910) | 0.624 |
| LightGBM, all 442 features | 0.611 |
| LightGBM without Vesta's V columns (ablation) | 0.610 |
| XGBoost | 0.582 |
| Random forest | 0.458 |
| Logistic regression | 0.443 |
| Decision tree | 0.385 |
| Isolation Forest (anomaly score) | 0.123 |

On the IEEE-CIS test period (3.49% fraud) the policy (costs for an online merchant, with sources:
[docs/ieee_cis.md](docs/ieee_cis.md#decision-policy-and-cost-assumptions)) reviews or declines 5.0% of payments
and flags 60.8% of fraud cases, at 46.0% lower cost than approving everything, with the review queue
(2.8%) inside its 3% limit ([docs/ieee_cis.md](docs/ieee_cis.md#review-queue)). Feature version 1.0.0 scored test PR-AUC 0.530; a
validation-only experiment found its card-group (card1) history features harmful, so
1.1.0 removed them and lets validation choose whether to use the remaining client-level
history features. It chose not to. The test set has been used twice (v1.0 and v1.1);
see [docs/ieee_cis.md](docs/ieee_cis.md#behaviour-features-v110).
To reproduce: run the PaySim commands above. Hyperparameter sampling, data
sampling and model seeds are fixed. Multi-threaded LightGBM/XGBoost training
is not guaranteed to be bit-identical across machines.

## Tests

```powershell
python -m pytest tests -q                # 275 tests, ~4 min (integration tests skip unless RISKSTREAM_TEST_* are set)
python -m pytest tests -q -m "not slow"  # skip the end-to-end training test
python -m ruff check src tests
```

| suite | covers |
|---|---|
| `tests/unit` | adapter mapping, every validation rule, duplicate handling, tolerance, ordering, synthetic generator determinism, EDA counts, split boundaries and disjointness |
| `tests/feature_parity` | window boundaries, same-step exclusion, no future leakage, labels never affect features, std/z-score math, offline vs. online parity, duplicate events, pruning |
| `tests/model` | metrics on hand-computed examples, cost policy, threshold optimizer, calibration, every estimator with NaN input, bundle round-trip and schema check, end-to-end training that reads test exactly once |

All tests use generated or hand-built data; none need the PaySim file.

## Project layout

```
configs/           data.yaml, features.yaml, model.yaml, thresholds.yaml
src/riskstream/    config, logging_config, cli
  data/            schema, adapters/, validation, ingestion, synthetic_generator, eda, splitting
  features/        registry, derive, offline, online, parity
  models/          estimators, evaluation, calibration, artifacts
  training/        tuning, pipeline
tests/             unit/, feature_parity/, model/
docs/              ml_pipeline.md, data_dictionary.md, decisions/
scripts/           generate_data_dictionary.py
data/, reports/, models/, mlruns/   generated (git-ignored)
```

## Roadmap

| phase | scope | status |
|---|---|---|
| 0 | workspace inspection, plan | done |
| 1 | config, logging, synthetic data, ingestion, validation, EDA, split | done |
| 2 | features, six model families + anomaly detector, tuning, calibration, thresholds, MLflow, artifacts | done |
| 3 | FastAPI inference service, PostgreSQL, decision policy | done |
| 4 | Redis online features, Redpanda streaming, outbox relay, replay, DLQ | done ([docs/streaming.md](docs/streaming.md)) |
| 5 | Docker Compose environment: app image, API + workers as containers, MLflow, Prometheus, Grafana | done ([docs/local_environment.md](docs/local_environment.md)) |
| 6 | Prometheus rules and alerts, Redis/PostgreSQL exporters, Grafana dashboards, runbooks | done ([docs/monitoring.md](docs/monitoring.md)) |
| 7 | drift, delayed labels, retraining with Prefect, champion/challenger | done ([Phases.md](Phases.md#phase-7-learning-from-outcomes)) |
| 7.5 | IEEE-CIS replay and transaction lifecycle | [end-to-end checks](docs/phase_7_5_10.md) complete |
| 8 | shadow and canary deployment, rollback | done ([release procedure](docs/phase_8.md)) |
| 8.5 | Interactive RiskStream Operations Console | [plan](docs/phase_8_5_1.md) and [offline walkthrough](docs/console/prototype.html) ready, live integration next |
| 9 | load testing, scaling, failure injection | pending |
| 10 | cloud-ready, not cloud-deployed: Terraform checked with `terraform validate` (no credentials), cost estimate, architecture diagram, deploy/destroy runbook; `apply` is never run | pending |
| 11 | CI/CD on GitHub Actions without AWS; deploy step written but manual and disabled; hardening | pending |

**Demo options.** The project is not deployed to AWS (cost). It is shown through a recorded walkthrough of the
scripted local demo ([Phases.md](Phases.md#d1b-demo-options-without-a-cloud-deployment)), this README with
screenshots and measured numbers, the [console prototype](docs/console/prototype.html), and optionally a time-boxed VPS or
Docker Compose demo. Limits: there is no proof of a managed-cloud run, and capacity numbers are from one laptop
(5.9 GB RAM) only.

## Limitations

* PaySim is synthetic; its fraud is easy to separate through the balance
  artifact. Results do not transfer to real data.
* Validation and test contain 804 and 838 fraud rows, so metric differences
  between strong models are within noise.
* The costs in `configs/thresholds.yaml` are assumptions, not business figures.
  Policies are therefore written as `unapproved`
  ([ADR 0006](docs/decisions/0006-decision-policy.md)).
* The MLflow model registry holds the IEEE-CIS champion and challenger bundles (Phase 7). The live PaySim model is not
  registered. Promotion moves registry aliases only; activating a model in the API is Phase 8.
* Model bundles are pickles: load them only from trusted locations, with the
  library versions in `requirements-lock.txt`.
