# Phase 8.5.13 | Guided demonstration mode

## Prepare the room

Open the [console](http://localhost:8000/console) in a paired browser.
Have the [recorded walkthrough](console/prototype.html) open separately from
disk before presenting. Its data is precomputed and includes the simulated
outcome in the file. Keep it separate from any blind investigation.

Choose **Guided demo → Start fresh replay** as a presenter. This creates a
new IEEE-CIS validation scenario with offset 0, count 1,024 and target 50
payments/s. Throughput depends on the worker and database. For a timed talk,
run the batch ahead of time, leave its clock unset, end the guide, then
select the same scenario and **Use selected replay**. Identify these as
previously scored transactions. Viewers can follow a prepared scenario.

The guide pins ieee_3405305 at offset 746. Its progress bar tracks the
presentation. The counts beside it track real scoring and relay progress.
Pause guide holds navigation while the backend keeps running. The replay's
own pause control affects the producer. Back changes the screen only.
Closing the guided dialog or ending the guide keeps the scenario and any
saved analyst actions. Reopening starts at the first slide with saved data.

## Five-minute script

| Time | Screens | Demonstration |
|---|---|---|
| 0:00 | Replay, Trace | Wait for the target commit or completed batch. Follow 134.95 dataset units through feature preparation, scoring and policy. |
| 0:45 | Explain | Compare 37.86% risk with 14.72% review and 43.95% decline. Show the strongest contributing inputs and the calibration step. |
| 1:30 | Policy | With all 1,024 payments scored, refresh a partial cohort. Try 40% review to propose approval, then 10% to see 52 reviews against 24 originally and 30 available slots. |
| 2:00 | Case | Inspect the original review. Ask for a finding before revealing feedback. Saving is optional and persists in this scenario. |
| 2:30 | Clock | Advance explicitly at batch end, +1 h and +2 h. Look for 7, 8 and 9 released outcomes. Check the pinned payment after each move. Select 30 days and advance again. |
| 3:15 | Performance, Drift | Contrast 1,024 mature payments with 32 released labels. Discuss missing decline outcomes. Compare two 500-payment windows and distinguish feature shifts from score shifts. |
| 4:00 | Evaluation, Capacity, Rollback, Summary | Inspect the historical challenger and its failed cost gates. Compare test A with the separate B1 shadow, B2 canary and B3 rollback recording. Finish by checking live configuration. |

These figures describe the reference model and policy. Read the displayed
values if the deployment changes. Historical evaluation and rehearsal data
come from separate samples. The guide cannot approve or deploy a model.

## Recovery and checks

- A prepared replay with an advanced clock keeps its released labels.
  Use a fresh scenario for a new blind investigation. The guide waits for
  the 30-day checkpoint before opening performance. Viewers need a presenter
  for advances or an already mature replay.
- When disconnected, use the local recorded walkthrough above. Its slider,
  clock and restart buttons affect only the local page. After reconnecting,
  select the saved scenario to inspect the real state.
- Run the checks sequentially from the repository root with the project
  environment and services available.

```powershell
node tests/guide.cjs
python -m scripts.validate_lifecycle --console
python -m ruff check src scripts tests
```

The Node check runs the controller with stand-in controls. The integration
suite processes a real disposable batch and checks policy effects, clock
visibility, case history, monitoring and release APIs. Browser verification
covers the connections between those screens.
