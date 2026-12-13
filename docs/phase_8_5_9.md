# Phase 8.5.9 Interactive Simulation Clock

## Live demonstration

Use the [local console](http://127.0.0.1:8000/console) with a presenter
session. Restart an older launcher with the virtual environment active.
No database migration is needed after 0009.

```powershell
python -m scripts.run_console --owner demo --analyst demo-analyst
```

1. Select a fresh completed validation replay, offset 0, count 1,024. Use
   Transaction simulator, Batch and Use demo cohort to create one if needed.
   A single-payment replay has a different reference time.
2. Open View cases and select **ieee_3405305**. Explain why the 37.86% score
   entered manual review. Optionally resolve it with a reason before seeing
   the simulated result. The analyst finding is stored independently.
3. Choose **Simulation clock** below the payment facts. **Open clock** on
   the overview provides the same controls for the whole scenario.
4. Select **Batch end**, review the UTC target and reason, then click
   **Advance clock**. Repeat for **1 hour** and **2 hours**. Selecting a
   preset only previews it. The next later preset is selected automatically.
5. Close the clock to inspect the lifecycle outcome stage and the Investigation
   summary. A resolved fraud or legitimate finding is compared with the
   released simulation. Inconclusive remains a separate finding.
6. Try **1 day** and **30 days**. Open **Recent advances** to show the
   last ten saved changes, actor, reason, recording time and simulated time.

| Preset | Seconds after final payment | Released out of 1,024 | Selected payment |
|---|---:|---:|---|
| Before first advance | No clock | 0 | Unknown |
| Batch end | 0 | 7 | Unknown |
| 1 hour | 3,600 | 8 | Unknown |
| 2 hours | 7,200 | 9 | Simulated fraud |
| 30 days | 2,592,000 | 32 | Simulated fraud |

The batch ends at 15:12:44 UTC on 2 May 2026. The payment occurred earlier,
at 12:24:46 UTC. Its simulated label becomes available at 17:00:59.748245
UTC, between the one-hour and two-hour presets. The two-hour preset therefore
shows it at 17:12:44 UTC. Seven other labels are already due at batch end.

These observations follow the project simulator. Released coverage counts
payments with observations. The remaining 992 payments at day 30 cannot be
classified as legitimate from lack of an observation.

## API and recovery

GET and POST share `/v1/console/scenarios/{scenario}/clock`. The browser
provides only a reason and an absolute target, for example

```json
{"elapsed_s": 3600, "reason": "Check first-hour outcome coverage"}
```

The API accepts whole seconds from 0 through 31,536,000 and a nonblank
reason up to 240 characters. Workspace scope is checked on reads and writes.
Only presenters can advance, with same-origin and CSRF checks. The service
derives the range from the scenario, reconciles scored membership and
fingerprints, and invokes the canonical IEEE-CIS label simulator. PaySim
remains separate.

The simulation epoch plus the maximum event offset relative to IEEE day
zero gives the batch end. Every target uses that same anchor. Repeating an
identical target is safe. An earlier target returns HTTP 409. Refresh the
saved time after a conflict or lost response. Start a new replay to reset.
Audit entries identify the console workspace presenter.

The database commits clock state, newly due observations, audit evidence
and console checkpoints together. Reopening the scenario reads the saved
clock from PostgreSQL. The client disables advances when disconnected and
updates the active payment from its time-gated lifecycle. Case findings and
original predictions are unchanged.

## Verification

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming
python -m ruff check src scripts tests
```

The console run uses disposable PostgreSQL storage and isolated broker
topics. It checks canonical release counts, hidden outcomes, duplicate
requests, rewind rejection, case preservation and clock recovery in a
fresh API instance. Reports are under `reports/phase_8_5_9`.
