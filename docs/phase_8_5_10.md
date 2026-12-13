# Phase 8.5.10 Performance monitoring

## Capstone walkthrough

Run the [clock demonstration](phase_8_5_9.md) with an IEEE-CIS validation
batch starting at offset 0, count 1,024. Use a fresh scenario for a repeat
presentation because the clock moves forward only.

1. Open **Performance** beside **Open clock**. A new replay prompts you to
   start the clock. Alternatively, open **Cohort performance** from a scored
   transaction such as `ieee_3405305` to select its serving role and versions.
2. Inside Performance choose **Simulation clock**, select **2 hours** and
   advance. Close the clock. Nine labels are available (0.88%) but no payment
   has reached the 720-hour maturity window. Precision, recall and cost are
   unavailable. This prevents fast feedback from determining the early score.
3. Advance to **30 days** and close the clock. All payments are old enough
   for evaluation. Only 32 have explicit feedback. Discuss the difference
   between elapsed time and evidence.
4. Expand **Weekly performance and calibration**. Results group by scoring
   week from the configured simulation epoch. Each week requires 200 mature
   payments. The overall view uses all mature payments and leaves rates
   unavailable when their denominator is zero.

## Verified day-30 results

| Decision | Mature | Known fraud | Confirmed legitimate | Unknown |
|---|---:|---:|---:|---:|
| Approve | 967 | 8 | 0 | 959 |
| Review | 24 | 4 | 20 | 0 |
| Decline | 33 | Unknown | Unknown | 33 |

Review precision is 4/24 (16.67%). Observed recall is 4/(4+8) (33.33%).
This measures the share of known fraud routed to review. The fraud status
of declined payments cannot be inferred. The review workload is 24/1,024
(2.34%) against a configured 3% limit.

The 991 mature approvals and reviews have mean predicted risk of 2.02%
and known fraud rate of 1.21%. Approvals without a chargeback contribute
no known fraud in that calculation. They remain unconfirmed in the table.
Selective feedback limits conclusions about calibration and overall accuracy.

| Estimated cost component | Dataset units |
|---|---:|
| Known approved fraud loss | 1,025.02 |
| Review handling | 168.00 |
| Expected leakage from reviewed fraud | 19.80 |
| False declines | Unknown |
| Observed subtotal | 1,212.82 |

The expected leakage uses the configured review catch rate. The subtotal
divided by all 1,024 mature payments is 1.18 units per mature payment.
The subtotal cannot establish the total cost of declines or prevented losses.

## Scope and verification

The read-only endpoint `GET /v1/console/scenarios/{scenario}/performance`
requires a paired session in the owning workspace. It accepts `role`
(champion or canary) and an optional `transaction_id`. A transaction selects
its matching model, policy and feature versions across the verified cohort.
Mixed versions require payment selection. A role without matching payments
returns no cohort. Clock changes refresh an open dashboard.

The live report uses saved decisions and labels released by the scenario
clock. It excludes hidden truth, future schedules, analyst findings and
Policy lab proposals. The performance request skips feature drift computation.

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming
python -m ruff check src scripts tests
```

The integration test reconciles mature counts directly against PostgreSQL.
It independently scores the validation feature table, simulates labels and
compares weekly and overall observed metrics with the console response.
JUnit evidence is stored under `reports/phase_8_5_10`.
