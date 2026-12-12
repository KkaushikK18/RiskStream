# Phase 7.5.10 lifecycle validation

## Repeat the checks

Use the project virtual environment, the local Compose credentials in .env, prepared
IEEE-CIS canonical splits and feature tables, and the pinned LightGBM bundle and
policy from [the serving audit](../scripts/audit_ieee_serving.py). From the repository root run

```powershell
docker compose up -d postgres redis redpanda
venv\Scripts\python.exe -m scripts.validate_lifecycle
```

The runner uses loopback ports 5433, 6379 and 19092. It creates a uniquely named
PostgreSQL database and drops it in a finally block. The test fixtures migrate and
recreate tables in that database, isolate Redis keys in DB 15 and remove temporary
Redpanda topics. Never point the underlying destructive integration fixtures at the
application database. Each run writes a JUnit XML file and two aggregate JSON reports
under `reports/phase_7_5_10/riskstream_validation_<unique id>/`. Require a zero exit
status. Individual JSON files can exist even when another check fails.

## How the test works

1. Replay 1,024 payments from validation offset 0 and another 1,024 from test offset
   10,000 in separate scenarios. Each includes an extra duplicate and a malformed
   message. The worker calls a real Uvicorn HTTP endpoint. Check one retry, one
   dead letter and exactly one durable decision and outbox row per distinct payment.
2. Hold the relay until all decisions commit. Fail one batch with an injected producer,
   verify retry status, then switch to a real Redpanda producer. Require a second
   attempt, unchanged prediction, zero backlog and all expected results on the broker.
3. Compare all 407 stored features per payment at float32 precision, including
   missing values. Verify calibrated probabilities within absolute tolerance 1e-12,
   exact decisions, and scenario-specific trace IDs against the source IDs.
4. Reject an incomplete batch. Start the clock, capture early coverage and advance
   90 simulated days. Check repeat and backwards requests, a released payment's
   timeline, and the matching monitoring cohort. Independently reconstruct the
   offline label plan and compare observed metrics, costs and review workload.
5. Start a fresh API instance against the same database and read back identical
   clock, monitoring and transaction timeline responses.
6. Run the PostgreSQL parity, concurrency, PaySim feature, Redis online store and
   Kafka recovery suites. Redis failure is injected at the store boundary. The
   consumer must retry and apply all five blocked events without dead letters.

## Interpretation and rollout gaps

HTTP timings measure successful initial worker requests through response body receipt.
They exclude queue wait, outbox delivery and label delay. Memory is the high-water mark
of the test process including API, model and offline computation, cumulative across
windows. Backlog is deliberately accumulated. These are local correctness checks,
not production throughput or capacity targets.

The two samples are historical slices. Reaching parity checks serving consistency,
not predictive quality. Observed metrics exclude unknown decline outcomes.
The test split is reserved for evaluation. Avoid tuning the policy to these results.
The broker and Redis remain running during failure injection. A fresh API instance
tests durable reconstruction without simulating machine loss. An interactive frontend,
continuous browser updates, retraining from replay data, and safe candidate rollout
remain separate work. No candidate was promoted.

## Local run on 13 December 2026

Champion `20261124083727-ieee_cis-lightgbm_no_behavior`, policy `ieee-1.1.0`.

| Measurement | Validation | Test |
|---|---:|---:|
| Payments | 1,024 | 1,024 |
| Feature values matched | 416,768 | 416,768 |
| Approve / review / decline | 967 / 24 / 33 | 987 / 30 / 7 |
| Initial / day 90 released labels | 7 / 32 | 2 / 48 |
| Features with PSI at least 0.25 | 11 | 7 |
| Score PSI | 0.080 | 0.043 |
| HTTP p50 / p95 / p99 (ms) | 30.0 / 53.7 / 87.3 | 29.9 / 48.3 / 74.4 |
| Process peak through window (MB) | 458.6 | 616.3 |
| Failed relay attempts injected | 500 | 500 |
| Held / final backlog | 1,024 / 0 | 1,024 / 0 |

All 2,048 decisions matched and all probabilities agreed within 1e-12.
Both score distributions stayed below the moderate PSI threshold even though
some individual features shifted. Review those features before drawing conclusions
about the need for retraining.
