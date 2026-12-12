# RiskStream project review

Review date **12 December 2026**. Baseline `main` at `dcc3c23` (9 December), aligned with the locally recorded `origin/main`. This review uses the source, configuration, commit history, 57 tracked Markdown files, and relevant local reports and artifacts. The checkout was clean when the review began.

## Objective and current state

RiskStream demonstrates the lifecycle of a real-time fraud scoring system built with traditional machine learning. A payment enters the API or stream, the service estimates fraud probability from information available at the time, and a separate policy decides whether to **APPROVE**, **REVIEW**, or **DECLINE**. The project also covers offline training, monitoring, delayed outcomes, and deciding whether a retrained model merits promotion.

**Phases 0–7 are implemented. Phases 8–11 are pending.** There are two working paths with different evidence:

| Path | What works | Dataset |
|---|---|---|
| Local online scoring | FastAPI, PostgreSQL, Redis, Redpanda, asynchronous scoring and events, health checks, metrics, alerts, and recovery tooling | PaySim-format mobile money replay |
| Offline modeling and model lifecycle | Ingestion, features, training, policy tuning, simulated delayed-label evaluation, drift, Prefect retraining, MLflow registry, and promotion gates | IEEE-CIS anonymized e-commerce data for the Phase 7 benchmark |

The API loads a single configured model bundle and policy from disk. The IEEE-CIS registry champion is an offline evaluation baseline. Moving a registry alias leaves the API on its configured bundle. There is no cloud deployment in the project scope, per the recorded cost decision. [Project phases](Phases.md) · [Workflow](workflow.md) · [Registry ADR](docs/decisions/0018-champion-challenger-promotion.md)

## How the pieces fit

```mermaid
flowchart LR
    A[Raw data] --> B[Validate, explore, split by time]
    B --> C[Build point-in-time features]
    C --> D[Train, calibrate, evaluate]
    D --> E[Model bundle and separate decision policy]
    E --> F[PaySim scoring API]
    G[PaySim replay] --> H[Redpanda ingested topic]
    H --> I[Scoring worker]
    I --> F
    F --> J[PostgreSQL transaction, prediction, outbox]
    J --> K[Relay publishes scoring and label events]
    K --> L[Feature consumer updates Redis]
    L --> F
    J -. History fallback .-> F
    F --> M[Prometheus and Grafana]
    C --> N[IEEE-CIS offline monitoring and retrain]
    N --> O[Compare challenger and champion]
    O --> P[Audited MLflow promotion if eligible]
```

### One payment through the online path

1. A client calls `POST /v1/score`, or a Redpanda message reaches the same API through the scoring worker. The API checks the request, API-key role, and transaction ID. An identical retry returns the stored result. A conflicting payload for the same ID returns `409`.
2. The feature layer starts with payment fields such as amount, type, sender balance before the transaction, and timestamp. It adds behavior from earlier hours. Redis provides account history when freshness checks pass. PostgreSQL provides the same feature semantics when Redis or the stream is unhealthy. If the model or database is unavailable, scoring fails closed with `503`.
3. The model produces a score, the calibrator maps it to a fraud probability, and the decision policy applies its thresholds. The response carries the decision, risk level, versions, and timing.
4. PostgreSQL commits the transaction, prediction, and outbox event together. The relay publishes scored and labeled events to Redpanda. The feature consumer processes scored events and updates Redis for later payments.
5. A labeler may later post an outcome to `POST /v1/labels`. Readers can inspect transactions, paginated predictions, and model and policy metadata. Liveness, readiness, and Prometheus metrics support operations. [API contract](docs/api.md) · [Event delivery and fallbacks](docs/streaming.md)

## What is complete

| Phase | What is implemented | Evidence |
|---|---|---|
| **0. Planning** | Repository layout, dataset inventory, portable configuration, milestones, and architecture decisions. | [Phase 0](Phases.md#phase-0-workspace-inspection-and-plan) |
| **1. Data foundation** | Polars adapters, deterministic synthetic data, schema and row checks, quarantine, SHA-256 input manifests, Parquet outputs, exploratory reports, and chronological splits. | [ML pipeline](docs/ml_pipeline.md) · [Data dictionary](docs/data_dictionary.md) |
| **2. Features, models and policy** | 34 PaySim features with shared offline and online formulas and 24-hour and 168-hour windows. Logistic regression, decision tree, random forest, XGBoost, LightGBM, a LightGBM ablation, and Isolation Forest. Trial search, class weighting, calibration, cost-based thresholds, evaluation, MLflow tracking, and versioned artifacts. | [Model methodology](docs/ml_pipeline.md) · [Point-in-time feature ADR](docs/decisions/0003-point-in-time-features.md) |
| **3. Online inference** | FastAPI with role-based hashed API keys, request and load limits, idempotent scoring and labels, version checks, masking, audit events, SQLAlchemy, and three Alembic migrations. History seeding, status, and repeatable serving parity commands are present. | [API](docs/api.md) · [Inference ADR](docs/decisions/0007-inference-service-design.md) |
| **4. Streaming and Redis** | Transactional outbox relay, Redpanda topics and scoring worker, Redis feature consumer, replay tooling with an optional hour barrier, freshness checks, PostgreSQL fallback, and a dead-letter queue with inspection and replay. | [Streaming](docs/streaming.md) · [Streaming ADR](docs/decisions/0008-streaming-and-online-store.md) |
| **5. Local container stack** | Shared non-root Python image, Compose profiles for application services, observability and MLflow, ordered initialization, resource limits, and Redis rebuild after cache loss. | [Local environment](docs/local_environment.md) · [Compose](docker-compose.yml) |
| **6. Observability** | Prometheus metrics and alerts, PostgreSQL and Redis exporters, three generated Grafana dashboards, structured logs, alert test cases, and incident runbooks. The current alert file has 25 rules, including two drift alerts added in Phase 7. | [Monitoring](docs/monitoring.md) · [Alert rules](infrastructure/prometheus/alerts.yml) · [Runbooks](docs/incident_runbooks.md) |
| **IEEE-CIS and review capacity** | IEEE-CIS adapter, stricter data checks, train-fitted encoders, ablations, merchant-perspective cost configuration, queue headroom, queue-limit telemetry, and a capacity alert. | [IEEE-CIS benchmark and costs](docs/ieee_cis.md) · [Queue ADR](docs/decisions/0013-review-queue-capacity.md) |
| **7. Learning from outcomes** | All five parts below, ending in an auditable champion/challenger process that rejected the first challenger. | [Phase 7](Phases.md#phase-7-learning-from-outcomes) · [Latest work log](notes.md#17-phase-7-part-5-championchallenger-and-promotion) |

### Phase 7 in detail

1. **Delayed labels.** `send-labels` simulates analyst outcomes and chargebacks from dataset truth. Approved fraud can return as a chargeback, reviewed cases go through a simulated analyst, and declined payments have no observed outcome. Delays are seeded per transaction, so replay and batching yield the same label. The sender uses the actual labels endpoint and the restricted `labeler` role. [ADR 0014](docs/decisions/0014-simulated-delayed-labels.md)
2. **Performance reporting.** `monitor-performance` uses simulated event time and excludes payments until their maturity cutoff. The IEEE-CIS default is 720 hours. Reports compare what the system could observe with dataset truth across all decisions. In the main run, 87,549 of 172,979 payments were mature. REVIEW precision was 25.4% in both views. REVIEW recall was 31.1% from observed labels and 16.6% using dataset truth. Declined fraud changes the denominator. A shorter 240-hour report illustrates late chargebacks as a separate source of bias. [ADR 0015](docs/decisions/0015-performance-on-matured-labels.md) · [720-hour report](reports/performance/ieee_cis-20261124083727-ieee_cis-lightgbm_no_behavior-ieee-1.1.0.md) · [240-hour report](reports/performance/ieee_cis-20261124083727-ieee_cis-lightgbm_no_behavior-ieee-1.1.0-maturity240h.md)
3. **Drift reporting.** `drift-report` computes feature and score Population Stability Index (PSI), uses the Kolmogorov–Smirnov statistic for additional context, and reports decision mix and fraud-rate shifts. The IEEE-CIS model used 407 features. A train-vs-train control flagged zero, observed weekly windows flagged 4–19, and an injected shift pushed the share to 12.8%, above the 10% alert threshold. Score PSI in the observed windows was 0.001–0.026. The implementation supplies its own drift engine. [ADR 0016](docs/decisions/0016-drift-monitoring.md) · [Local drift report](reports/drift/ieee_cis-20261124083727-ieee_cis-lightgbm_no_behavior-val-test-w7.md)
4. **Retraining.** `run-flow retrain` invokes Prefect on the host with a temporary server. At simulated day 182 the run fitted on days 0–121 and validated on days 122–151, keeping the original test table out of retraining. It reused the existing feature version, used ground truth for matured payments, tuned an unapproved policy, and registered a challenger. Its validation PR-AUC was 0.6197 on its own tuning window. [ADR 0017](docs/decisions/0017-retraining-flow.md) · [Retrain report](reports/retrain/20261209070706-ieee_cis-retrain-lightgbm_no_behavior.md)
5. **Comparison and promotion.** `compare-models` evaluates both bundles and their policies on the same later, matured window. The rule requires at least 14 days and 300 fraud cases. All six gates must pass: at least 1% cost improvement, a positive one-sided 95% bootstrap lower bound, queue capacity, calibration limits, a PR-AUC regression limit, and the same feature version. A passing evaluation against the current champion and a named approver are required for `promote-model`. Successful promotion is covered by tests. The completed run exercised rejection. A read-only query of the local MLflow SQLite file confirmed aliases `champion` → version 2 and `challenger` → version 1. [Promotion rule](configs/promotion.yaml) · [Comparison report](reports/comparison/20261209070706-ieee_cis-retrain-lightgbm_no_behavior-vs-20261124083727-ieee_cis-lightgbm_no_behavior.md)

The comparison covered days 152–181, **85,429 payments and 2,994 fraud cases**. Champion policy cost was **285,780** versus **292,012** for the challenger, or approximately **2.2% higher** for the challenger. PR-AUC was 0.5534 versus 0.5513. The challenger passed four gates and failed both cost gates. Both training windows were similar, and the comparison aged existing evaluation data using the simulated clock. [Comparison report](reports/comparison/20261209070706-ieee_cis-retrain-lightgbm_no_behavior-vs-20261124083727-ieee_cis-lightgbm_no_behavior.md)

## Datasets, results, and limits

| Dataset | Evidence and appropriate interpretation |
|---|---|
| **PaySim** | 6,362,620 simulated payments, 8,213 fraud rows, no quarantined rows. Train/validation/test cutoffs are hours 595 and 669. LightGBM achieved 0.9999 validation and 1.0000 test PR-AUC at reported precision. In 97.82% of fraud rows, the amount equals the sender's balance. Removing balance features reduced **validation** PR-AUC to 0.6222. PaySim is the online engineering demo. [EDA](reports/eda/paysim/eda_summary.md) · [Model report](reports/model_evaluation/20261120113918-paysim/report.md) |
| **Synthetic** | The seeded generator creates PaySim-format data with rule-based fraud. The checked-in run validated 50,000 rows. This path is useful for repeatable tests and smoke runs. [Validation report](reports/eda/synthetic/validation_report.md) · [Example model run](reports/model_evaluation/20261120113819-synthetic/report.md) |
| **IEEE-CIS** | 590,540 labeled transaction records joined with anonymized identity data, 590,537 valid after quarantine, and roughly 3.5% fraud. Splits are days 0–120, 121–150, and 151–181. Selection on validation favored 407 features without the custom history features from the 442-feature full set. Reported test PR-AUC rose from 0.530 to 0.556 across feature versions, with ROC-AUC 0.910 in the later run. The original test window has been revisited, including in the Phase 7 comparison. [Data and methodology](docs/ieee_cis.md) · [Current model report](reports/model_evaluation/20261124083727-ieee_cis/report.md) |
| **BAF and Credit Card Fraud** | Raw local folders exist. There is no implemented adapter, CLI dataset route, or benchmark report here for either. The roadmap lists a fairness study and another benchmark as later ideas. [Dataset configuration](configs/data.yaml) · [Later work](Phases.md#phase-11-cicd-on-github-actions-and-hardening) |

The IEEE-CIS policy reserves 25% of the 3% review capacity when tuning. On its test split the review share was **2.79%**, down from 3.73% under the earlier policy. **60.8% of fraud cases** received REVIEW or DECLINE, and modeled cost was **46.0% lower than approving every payment**. Those figures reflect the stated merchant-cost assumptions and one benchmark window. The policy uses fixed cutoffs, so the review share can exceed the target when traffic changes. [IEEE-CIS outcomes](docs/ieee_cis.md#result) · [Cost configuration](configs/thresholds_ieee_cis.yaml)

Historical engineering checks document 11,805 API-scored PaySim transactions with zero parity mismatches, about **40 ms server p95** in local replay, **0.92 s p95 from scoring to Redis apply**, and **199 s** to usable Redis features after an empty restart, down from 562 s. These measurements are from the development laptop under the documented workloads. The 121 s figure is the bootstrap stage, while 199 s is the end-to-end recovery. PostgreSQL serves history during the rebuild. The outbox and broker use at-least-once delivery, with a 7-day Redis event deduplication window and a brief stale-consumer detection window. [README parity measurements](README.md#measured-locally-2026-11-21) · [Local measurements](docs/local_environment.md#measured-2026-11-21-development-laptop) · [Recovery notes](notes.md#faster-bootstrap-results) · [Streaming consistency](docs/streaming.md#consistency-model)

## What remains

| Phase | Missing deliverables |
|---|---|
| **8. Safe live rollout** | Multiple models loaded for serving, shadow inference and analysis, deterministic canary routing, promotion-to-serving activation, rollout guardrails, manual and automatic rollback, release dashboard and runbook, and amount-aware policy rollout. The database already has prediction-role and deployment-history structures. [Phase 8](Phases.md#phase-8-safe-model-rollout) |
| **9. Load, scale, and failures** | Automated steady, ramp, spike, and soak workloads, saturation throughput, multi-instance tests, repeatable dependency failure injection under load, capacity report, and measurement-based SLOs. The Redis outage and recovery exercises give a starting point. [Phase 9](Phases.md#phase-9-load-scale-and-failure-testing) |
| **10. Terraform and cloud design** | Terraform modules and validation, sizing and cost estimate, cloud architecture diagram, and deploy/destroy runbook. The recorded scope is validation without AWS credentials or resource creation. The checked-out repository has no Terraform files. [Phase 10](Phases.md#phase-10-cloud-ready-terraform-not-deployed) |
| **11. CI/CD and hardening** | GitHub Actions workflows, automated live integration and image checks, scans, artifact trust controls, operational hardening, backup/restore drill, and the planned disabled deployment definition. There are no tracked `.github/workflows` files. [Phase 11](Phases.md#phase-11-cicd-on-github-actions-and-hardening) |

Three gaps within the existing scope matter when interpreting Phase 7:

- **Monitoring and retraining use host commands.** Drift alert rules exist and check report freshness. The repository has no standing retrain schedule or alert-to-retrain controller. The labeled-performance command exports batch metrics when run. [Monitoring](docs/monitoring.md#performance-on-matured-labels-phase-7-part-2) · [Retrain flow](src/riskstream/flows/retrain.py)
- **The feedback loop remains simulated.** IEEE-CIS runs offline. There is no online IEEE-CIS request and feature pipeline, real chargeback feed, or retraining treatment for selectively observed production labels. The first challenger compares offline with full dataset truth. [IEEE-CIS ADR](docs/decisions/0011-ieee-cis-offline-dataset.md) · [Retrain ADR](docs/decisions/0017-retraining-flow.md)
- **Promotion needs stronger artifact binding before it becomes a release control.** Code inspection shows that promotion looks up a passing evaluation using model versions and then resolves the current default policy by filename. The evaluation retains a policy version label and a shortened rule hash, but promotion does not verify the exact evaluated policy file or the current rule hash. A newly tuned policy can retain the same version label. The approved file, registry mutations, and database audit are also separate writes. A successful real promotion and partial-failure recovery were outside this review. [Promotion code](src/riskstream/training/compare.py) · [Policy selection](src/riskstream/monitoring/performance_sources.py)

## Repository and document guide

| Where | What to look for |
|---|---|
| `src/riskstream/cli.py`, `configs/`, `pyproject.toml`, `Makefile` | CLI entry points, paths and defaults, threshold and promotion YAML, dependency declarations, and convenience commands. The lock files distinguish application runtime from the full local analysis environment. |
| `src/riskstream/data/`, `features/`, `models/`, `training/` | Data contracts, adapters and validation, feature schema and derivation, estimator and calibration interfaces, bundle metadata, training, tuning, policy selection, retraining, and comparison. |
| `src/riskstream/api/`, `inference/`, `storage/` | HTTP contract, startup and dependencies, auth, scoring and feature-source choice, database roles and migrations, transaction history, predictions, labels, deployments, evaluations, audit and outbox records. |
| `src/riskstream/streaming/`, `labels/`, `flows/`, `monitoring/` | Replay and consumers, outbox publishing, delayed-label simulation, Prefect flow, online metrics, and offline or live-database report sources. |
| `infrastructure/`, `scripts/`, `tests/` | PostgreSQL initialization, Prometheus and Grafana configs, dashboard generation and query checks, operational demos, and unit, parity, API, storage, model, streaming, and live integration tests. |
| `reports/eda/`, `reports/model_evaluation/`, `reports/experiments/` | Validation and exploratory reports, five training summaries, and three IEEE-CIS history-feature experiments. Each report describes a particular run. |
| `reports/policy/`, `reports/performance/`, `reports/drift/`, `reports/retrain/`, `reports/comparison/` | Threshold and cost sensitivity reports, two label-maturity analyses, local drift results, challenger training evidence, and the rejection decision. Drift outputs and many companion JSON files and plots are generated and Git-ignored. |
| `data/`, `models/`, `mlruns/`, `mlflow.db`, `logs/`, `secrets/`, `venv/` | Local working data, fitted artifacts, tracking, logs, credentials, and Python environment. A fresh clone needs its own local data and artifacts for the full demo. |

The 18 architecture decision records form a useful sequence. **0001–0006** explain schema, chronological splits, point-in-time features, leakage, imbalance and calibration, and independent policies. **0007–0010** explain inference, event delivery, Compose, and observability. **0011–0013** describe IEEE-CIS, its merchant-cost assumptions, and review capacity. **0014–0018** document each learning-from-outcomes decision. [ADR directory](docs/decisions/) · [Phase 7 part 2 plan](.agents/tasks/phase7-part2/plan.md) · [Phase 7 part 2 review](.agents/tasks/phase7-part2/review.md)

### Documentation discrepancies

- The README opening still says Phases 0–5 and lists monitoring and retraining as future work. Its roadmap and Phase 7 command sections are more recent. The workflow's Phase 7 section and some of the Phase 7 example commands in `Phases.md` still describe implemented work as planned. [README](README.md) · [Workflow](workflow.md) · [Phase 7](Phases.md#phase-7-learning-from-outcomes)
- The 275- and 356-test counts and the 15-ADR snapshot are historical. The latest work log records 410 passing tests with services available, there are 18 tracked ADRs, and the current Prometheus config has 25 alert definitions. Descriptions listing 23 alerts predate the two drift rules. [Latest test history](notes.md#17-phase-7-part-5-championchallenger-and-promotion) · [Alert definitions](infrastructure/prometheus/alerts.yml)
- The retrain report predates champion registration, and the comparison report records the later rejection. The README dataset note describes PaySim and synthetic data; the IEEE-CIS guide documents real anonymized data used offline. The cloud-ready phrasing in the roadmap describes the desired Phase 10 outcome. [Retrain report](reports/retrain/20261209070706-ieee_cis-retrain-lightgbm_no_behavior.md) · [IEEE-CIS guide](docs/ieee_cis.md) · [Phase 10](Phases.md#phase-10-cloud-ready-terraform-not-deployed)

## Checks in this review

- `python -m pytest tests -q` finished with **388 passed and 22 skipped** out of 410 in 2 minutes 27 seconds. The skips were 21 integration cases requiring live PostgreSQL, Redis, or Redpanda settings and one promtool check requiring Docker. The small IEEE-CIS test fixture produced an Isolation Forest sample-size warning. Prefect emitted the documented shutdown logging exception after the successful test run.
- `ruff check src tests` passed in the existing Python 3.14.3 environment.
- `docker compose --profile app --profile observability config --quiet` passed. The Docker Desktop Linux engine was unavailable, so the live stack, dashboard queries, and container benchmarks were not rerun.
- A read-only query of the local `mlflow.db` confirmed the expected IEEE-CIS aliases. Database integration and model registry behavior outside the local SQLite file rely on the test and historical evidence above.
- The project code, original documentation, datasets, and model artifacts were left as found. This review adds this Markdown file.
