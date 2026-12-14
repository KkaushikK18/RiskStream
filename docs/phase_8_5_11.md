# Phase 8.5.11 Drift monitoring

## Live walkthrough

1. In the [console](http://127.0.0.1:8000/console), select a completed
   IEEE-CIS replay. Start its simulation clock at batch end if needed.
   Select **Drift** next to **Performance**.
2. First try a single payment. The console reports the sample shortfall.
   Waiting for more outcomes cannot create more scored payments.
3. Select the validation batch at offset 0 with 1,024 payments. Open
   **Drift** again. Alternatively, open payment `ieee_3405305`, choose
   **Cohort performance**, then **Drift**. That route selects the same
   serving role, model, policy and feature versions as the chosen payment.
4. Filter features to **Drifted** and search for `hour_of_day`. Clear the
   search and choose **Not evaluated** to inspect missing reference data.
5. Compare the decline share with score PSI. Switch to **Performance** to
   check available outcomes. Advancing the simulation clock can release
   labels but leaves saved input values, predictions and decisions unchanged.
6. Read **Offline retraining**. A historical challenger run is separate
   from this replay. No training, promotion or rollback occurs here.

## Validation example

The report compares the first 500 payments through `ieee_3405058` with the
last 500 starting at `ieee_3405083`. It skips the middle 24. These are two
windows within the same replay. Neither is a training baseline.

| Measure | First 500 | Last 500 | Change |
|---|---:|---:|---:|
| Mean predicted risk | 2.97% | 6.57% | +3.61 percentage points |
| Approvals | 480 (96.0%) | 464 (92.8%) | −3.2 percentage points |
| Reviews | 12 (2.4%) | 12 (2.4%) | 0 |
| Declines | 8 (1.6%) | 24 (4.8%) | +3.2 percentage points |

Changes use the original values before rounding. Population Stability Index
(PSI) compares the proportions in bins defined by the reference window.
RiskStream uses PSI below 0.10 for stable, 0.10 to below 0.25 for moderate,
and at least 0.25 for drifted. These are operational thresholds. The
Kolmogorov-Smirnov statistic (KS) measures the largest absolute distance
between the two empirical cumulative distributions of finite values.

The model score PSI is 0.0797 and KS is 0.1040. The stable PSI classification
can coexist with more high scores crossing the decline cutoff. Of 407 input
features, 312 were stable, 83 moderate, 11 drifted and one had no finite
reference values. The drifted share is 11/406, or 2.71%. The largest feature
PSI was 17.0608 for hour of day. Chronological windows can cover different
hours. Check comparable time periods and input quality before attributing a
shift to fraud or concluding that prediction quality changed.

## Evidence and API

The read-only console route is
`GET /v1/console/scenarios/{scenario}/performance?view=drift&role=champion`.
It accepts an optional `transaction_id` and supports the canary role.
The active session must own the workspace. A verified clock fixes scenario
membership. Mixed versions require selecting a payment. Results include
aggregate distribution statistics and window boundaries without raw vectors,
oracle labels or future schedules. Drift requires 1,000 matching payments
but does not require 30 days of label maturity.

The investigation signal fires for any drifted feature or drifted score.
This differs from the separate widespread-feature alert threshold. When
available, the console displays summary fields from the latest matching
IEEE-CIS JSON report in `reports/retrain`. If no matching report is present,
it says so. The [recorded example](../reports/retrain/20261209070706-ieee_cis-retrain-lightgbm_no_behavior.md)
used a different training and validation window. Its validation PR-AUC is
not an evaluation on the current replay.

## Verification

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming tests/unit/test_drift.py
python -m ruff check src scripts tests
```

The console suite exercises insufficient and full samples, role and workspace
scope, mixed versions, model-matched offline reports, synthetic shifts and
clock recovery. The replay compares score statistics, decision shares and
the highest-ranked features with the offline validation feature table.
