## 1. What has been implemented

|Feature|Status|
|---|---|
|Guided demonstration launcher|✅|
|Fresh 1,024-transaction replay|✅|
|Previously prepared replay support|✅|
|Automatic transaction targeting|✅|
|Twelve-step interactive walkthrough|✅|
|Presenter instructions at every stage|✅|
|Presentation progress indicator|✅|
|Back and Next navigation|✅|
|Independent presentation pause and resume|✅|
|Evidence-based navigation restrictions|✅|
|Offline recorded demonstration|✅|
|Live, historical and rehearsal identification|✅|

## 2. How to start your demonstration

Click **Guided demo**. You will have two options.

### Option A — Start fresh replay

- Creates a new IEEE-CIS validation scenario.
- Processes 1,024 transactions.
- Targets 50 transactions per second, subject to actual processing capacity.
- Tracks payment `ieee_3405305`.
- Begins with an untouched simulation clock.
- Processes transactions through the existing streaming infrastructure.

### Option B — Use selected replay

- Opens an existing compatible scenario.
- Avoids waiting for transaction processing.
- Preserves previously recorded decisions and clock advances.
- Allows you to demonstrate the workflow immediately.

**My recommendation for your capstone:** Prepare a fresh batch before the presentation and leave its simulation clock untouched. This lets you demonstrate the investigation and delayed feedback interactively without spending presentation time waiting for ingestion.

## 3. The complete guided journey

The guide contains twelve stages.

|Step|Screen|What you demonstrate|
|---|---|---|
|01|Replay|Real-time transaction ingestion and processing|
|02|Trace|Complete transaction lifecycle|
|03|Explain|Explainable AI and model reasoning|
|04|Policy|Interactive threshold experimentation|
|05|Case|Human fraud investigation|
|06|Clock|Delayed fraud feedback|
|07|Performance|Model performance and label maturity|
|08|Drift|Changing transaction distributions|
|09|Evaluation|Champion versus challenger comparison|
|10|Capacity|Operational deployment restrictions|
|11|Rollback|Shadow testing, canary and rollback|
|12|Summary|Final model governance decision|

Every stage contains presenter instructions explaining what to show and discuss with your reviewers.

## 4. What I actually tested in the browser

I started a fresh replay and completed the entire twelve-stage walkthrough.

### Transaction processing

|Measurement|Verified result|
|---|--:|
|Transactions scored|1,024|
|Transactions relayed|1,024|
|Selected transaction|`ieee_3405305`|
|Transaction amount|134.95 units|
|Fraud probability|37.86%|
|Original decision|REVIEW|

### Interactive policy simulation

I tested both threshold experiments.

|Review threshold|Payment decision|Review queue|
|---|---|--:|
|Original 14.72%|REVIEW|24|
|40%|APPROVE|0|
|10%|REVIEW|52|

The 10% experiment exceeded the available capacity of 30 reviews by **22 payments**.

The original stored decision remained unchanged.

### Simulation clock

I manually advanced the clock through the guided interface.

|Simulated time|Released outcomes|Selected payment|
|---|--:|---|
|Batch end|7|Unknown|
|+1 hour|8|Unknown|
|+2 hours|9|Simulated fraud confirmed|
|+30 days|32|Simulated fraud confirmed|

The guide prevented progression to mature performance analysis until the required clock checkpoint was reached.

### Performance monitoring

|Metric|Verified result|
|---|--:|
|Mature transactions|1,024|
|Released outcomes|32|
|Unknown outcomes|992|
|Observed review precision|16.67%|
|Observed recall|33.33%|

### Model governance

I also verified navigation through the following stages.

- Historical challenger rejection.
- Review capacity failure.
- Shadow deployment evidence.
- 1% canary rehearsal.
- Rollback evidence.
- Current baseline routing.

The demonstration finished successfully and preserved the scenario.

## 5. Smart presentation controls

The guide includes several safeguards for your presentation.

- **Pause guide** pauses guided navigation while transaction processing continues.
- **Back** returns to an earlier screen without reversing the simulation clock.
- **Next** waits for required evidence where applicable.
- **End guide** exits without deleting the scenario.
- **Prepared replay** lets you return to previously processed evidence.
- **Viewer mode** respects existing read-only permissions.

I verified that transactions continued processing while the guide was paused.

## 6. Offline emergency demonstration

If Docker, PostgreSQL, Redpanda or the scoring service becomes unavailable during your presentation, you have a standalone fallback.

[Open the offline recorded demonstration](C:/Users/Kaushik/Desktop/RiskStream/docs/console/prototype.html)

It supports transaction inspection, threshold experimentation, simulated time progression and release evidence without requiring a running backend.

It is explicitly marked **RECORDED DEMO · OFFLINE**.

## 7. Live versus recorded functionality

For technical accuracy during your viva, remember which components use which evidence.

|Component|Evidence source|
|---|---|
|Transaction processing|Live historical replay|
|Model inference|Actual trained model|
|Decision explanation|Computed explanation|
|Policy experimentation|Actual stored predictions|
|Investigation|Persistent case records|
|Delayed feedback|Simulated label mechanism|
|Performance and drift|Computed scenario metrics|
|Challenger evaluation|Historical evaluation records|
|Canary and rollback demonstration|Recorded isolated integration test|

The guide does not automatically retrain or deploy a model. Deployment authority remains with the existing operator workflow.

## 8. Testing results

|Validation|Result|
|---|---|
|Console integration and regression suite|✅ 60/60 passed|
|Guided navigation tests|✅ Passed|
|Evidence restriction tests|✅ Passed|
|Clock progression tests|✅ Passed|
|Offline walkthrough tests|✅ Passed|
|Live twelve-stage browser walkthrough|✅ Passed|
|JavaScript syntax validation|✅ Passed|
|Ruff code quality checks|✅ Passed|
|Docker service health|✅ Healthy|

An initial test run exposed an incorrectly scoped test assertion. I corrected it and reran the complete console suite successfully.

[View final test report](C:/Users/Kaushik/Desktop/RiskStream/reports/phase_8_5_13/riskstream_validation_0b9b4d3ec3b6473694bc0bf3f0112731/checks.xml)

## 9. Documentation

I have also prepared a presentation walkthrough specifically for your capstone.

- [Phase 8.5.13 — Five-minute presentation guide](C:/Users/Kaushik/Desktop/RiskStream/docs/phase_8_5_13.md)
- [Updated project roadmap](C:/Users/Kaushik/Desktop/RiskStream/Phases.md)
- [Updated implementation notes](C:/Users/Kaushik/Desktop/RiskStream/notes.md)
- [Updated README](C:/Users/Kaushik/Desktop/RiskStream/README.md)

## 10. Current project progress

|Phase|Module|Status|
|---|---|---|
|8.5.9|Interactive Simulation Clock|✅ Complete|
|8.5.10|Model Performance Monitoring|✅ Complete|
|8.5.11|Drift Monitoring|✅ Complete|
|8.5.12|Model Release and Governance|✅ Complete|
|8.5.13|Guided Demonstration Mode|✅ Complete|
|**8.5.14**|**Complete Console Integration Testing**|**Next**|

**The console is running and ready for you to explore.** The scenario I tested has already reached the 30-day checkpoint, so select **Start fresh replay** if you want to experience the fraud outcome being revealed for the first time.