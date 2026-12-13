# Phase 8.5.5 Transaction lifecycle visualization

## Present a payment

Use the [local launcher and pairing guide](phase_8_5_2.md). Start a new launcher
process after upgrading the API. No schema migration beyond 0008 is required.

1. Open [the console](http://127.0.0.1:8000/console) as a presenter. Choose
   **Transaction simulator**, **Single row**, then **Use demo payment**.
   Verify validation offset 746 and the ID `ieee_3405305`.
2. Leave **Open lifecycle when the payment enters the queue** selected and choose
   **Replay payment**. The first available checkpoint opens the payment. Processing
   may finish before the browser receives its first update.
3. Start **Play walkthrough**. Pause on **Feature preparation** to show the recorded
   feature count. Move to **Model prediction** and **Policy decision** to distinguish
   calibrated risk from the action. The baseline payment has 407 model inputs and
   about 37.86% predicted risk. Its REVIEW decision falls between the baseline
   review and decline cutoffs. The console reads actual stored values.
4. Show **Decision stored** and **Result publication**. A stored decision can still
   await delivery. Expand **Delivery history** to compare checkpoint order and
   attempt IDs. An acknowledgement can be recorded after the worker has finished.
5. Choose **Retry at scoring API**. Expand **Scoring retries** to see the original
   result returned. Check that the score count stays constant and the duplicate
   count increases. This HTTP retry intentionally has no new broker delivery.
6. Select **Simulated outcome**. Unknown means there is no released label. A REVIEW
   decision alone cannot establish fraud. The view refreshes when the existing clock
   service releases evidence. Interactive clock controls are a later phase.

For a batch, select a payment in activity or a transaction ID in checkpoints.
The lookup accepts any queued ID in the selected scenario, even outside the latest
100 decisions. **Reopen** recalls the last successfully inspected payment until
the scenario is reset or changed. Use the same lookup with the demo payment in
the 1,024-row cohort. Each scenario has its own trace and clock.

## Reading the evidence

| Phase | Evidence |
| --- | --- |
| Source | Queue registration and worker-reported event generation time |
| Broker | Producer acknowledgement, worker-reported topic, partition, offset and receipt |
| Scoring | Validation, feature preparation, model prediction and policy action recorded at commit |
| Delivery | Durable decision and independent outbox relay state |
| Outcome | Clock-gated simulated label, when released |

A stage marked **reported** comes from delivery metadata. **Pending** means the
corresponding evidence has yet to arrive. **Unknown** covers missing instrumentation
or legacy records. **Retry pending** indicates a relay attempt failed. **Completed**
requires supporting evidence. The step order illustrates the processing path.
Use the journal cursor for recorded order. All displayed timestamp strings in the
lifecycle are UTC. Event seconds and the simulated clock belong to the dataset.
The commit checkpoint is written inside the scoring transaction. It is not a
measurement of the exact physical commit instant.

The walkthrough advances a highlight every 2.4 seconds. Pause and restart affect
only the highlight. The producer and live feed continue. With a stage focused,
use arrow keys, Home or End. Tab reaches actions and expandable evidence, Enter
or Space activates them and Escape closes the dialog. Narrow screens stack the
decision and journey. The animation is opt-in.

## API and isolation

`GET /v1/console/scenarios/{scenario}/transactions/{tid}/lifecycle` requires a
paired session, workspace access and a matching queue item. Both presenters and
viewers can read it. The response is marked no-store. The action to retry a score
remains presenter-only. PaySim uses its separate scoring receipt and has no
IEEE-CIS scenario or clock.

The journal projection returns the latest 100 matching delivery and decision
checkpoints without raw payload details. The trace is null before commit. After
commit the service uses the existing timeline reader, returning the latest 25
accepted retries plus a total. The original API retains its full retry history.
Only the clock-gated timeline can supply an outcome. Raw input fields, feature
vectors and internal relay errors are excluded. The console listens for related
checkpoints, coalesces refreshes and discards stale responses after a switch.
**Refresh trace** requests a fresh read without restarting the replay.

## Verification

Run these commands in the project environment.

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming
python -m ruff check src scripts tests
```

The console suite writes JUnit evidence under `reports/phase_8_5_5`. It uses a
disposable database. The integration test compares the console trace with the
reader API through real broker processing, forced relay failure, recovery and
retry. Additional tests cover missing trace and outbox evidence, history limits,
viewer access, workspace isolation and the exact outcome release boundary.

For browser verification repeat the walkthrough, pause before the score arrives,
then verify that the stored result still appears. Check keyboard navigation and
reopening the same ID. Repeat at 1366 and 390 pixel widths. Verify that switching
scenarios clears the selection and a viewer has no retry button.
