## 1. What this phase accomplishes

Your system can now investigate whether transaction behaviour is changing over time, even before fraud confirmation becomes available.

For example, suppose your model normally processes transactions during daytime hours, but suddenly encounters significantly different transaction patterns at night.

Even if the model continues generating predictions, the incoming data distribution might have changed.

Drift monitoring helps identify these changes.

## 2. Features implemented

|Feature|Status|
|---|---|
|Feature drift detection|✅|
|Model score drift detection|✅|
|Population Stability Index (PSI)|✅|
|Kolmogorov–Smirnov statistic (KS)|✅|
|Decision distribution comparison|✅|
|Missing-value monitoring|✅|
|Searchable feature-level analysis|✅|
|Drift severity filters|✅|
|Insufficient sample protection|✅|
|Historical retraining evidence|✅|
|Integration with simulation clock|✅|

## 3. Actual results from your dataset

I tested the existing 1,024-payment IEEE-CIS validation scenario.

The system compares two independent, non-overlapping windows.

```
          1,024 Transactions
                  │
    ┌─────────────┼─────────────┐
    ▼             ▼             ▼
 First 500     Middle 24     Last 500
 Reference     Excluded      Current
    │                            │
    └──────── Comparison ────────┘
                  │
                  ▼
           Drift Analysis
```

### Feature drift results

|Metric|Result|
|---|--:|
|Total features|407|
|Evaluated features|406|
|🟢 Stable|312|
|🟡 Moderate drift|83|
|🔴 Drifted|11|
|Unable to evaluate|1|
|Drifted feature percentage|2.71%|
|Largest shifting feature|`hour_of_day`|

### Model score drift

|Metric|Result|
|---|--:|
|Score PSI|0.0797|
|Score KS|0.1040|
|Overall score classification|🟢 Stable|

### Decision distribution changes

|Decision|First 500|Last 500|
|---|--:|--:|
|APPROVE|96.00%|92.80%|
|REVIEW|2.40%|2.40%|
|DECLINE|1.60%|4.80%|
|Mean predicted fraud risk|2.97%|6.57%|

This is an interesting finding for your capstone. The decline rate tripled, while the overall score PSI remained within the stable range.

## 4. How the system classifies drift

Your project uses the following predefined PSI thresholds.

|PSI value|Classification|
|---|---|
|Below 0.10|🟢 Stable|
|0.10 to below 0.25|🟡 Moderate|
|0.25 and above|🔴 Drifted|

The dashboard also displays KS statistics and missing-value percentages for individual features.

Importantly, drift indicates a potential reason for investigation. It does not automatically establish that model accuracy has deteriorated.

## 5. How to demonstrate this to reviewers

1. Open your **1,024-payment scenario**.
2. Click **Drift** beside Performance.
3. Show the difference between the reference and current windows.
4. Select the **Drifted** filter.
5. Search for `hour_of_day`.
6. Show the change in decline rates.
7. Switch between Performance and Drift.
8. Show the offline retraining evidence.

The dashboard also displays your separately completed historical retraining experiment.

|Retraining evidence|Value|
|---|--:|
|Training rows|116,279|
|Validation rows|85,043|
|Validation PR-AUC|0.6197|
|Simulated training day|182|

Drift detection does not automatically initiate retraining or deploy a replacement model. Those decisions remain governed separately.

## 6. Testing completed

|Test|Result|
|---|--:|
|Docker-backed console and drift validation|46 passed|
|API, storage, streaming and drift regression suite|202 passed|
|Independent offline numerical comparison|Passed|
|Single-payment insufficient sample protection|Passed|
|Full cohort browser verification|Passed|
|Feature search and filtering|Passed|
|Code quality checks|Passed|

The initial integration run encountered a five-second HTTP timeout during drift computation. I increased the test request timeout to 30 seconds and successfully reran the complete suite.

## 7. Documentation

- [Phase 8.5.11 implementation and demonstration guide](C:/Users/Kaushik/Desktop/RiskStream/docs/phase_8_5_11.md)
- [Updated project roadmap](C:/Users/Kaushik/Desktop/RiskStream/Phases.md)
- [Updated project notes](C:/Users/Kaushik/Desktop/RiskStream/notes.md)
- [Successful integration test evidence](C:/Users/Kaushik/Desktop/RiskStream/reports/phase_8_5_11/riskstream_validation_093025d02016474baa3e5a591d6d6d4b/checks.xml)

## 8. Remaining phases

|Phase|Feature|Status|
|---|---|---|
|8.5.11|Drift Monitoring|✅ Complete|
|**8.5.12**|**Model Release and Governance**|**Next**|
|8.5.13|Guided Demonstration Mode|Pending|
|8.5.14|Complete Console Integration Testing|Pending|

The next phase will address another important capstone question:

**When a new model is trained, how does RiskStream decide whether it is actually safe and beneficial to replace the existing model?**

That will bring champion–challenger comparison, release eligibility, deployment governance, canary evaluation and rollback visibility into your frontend.