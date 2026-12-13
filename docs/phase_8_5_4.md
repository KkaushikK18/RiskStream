# Phase 8.5.4 Transaction simulator

Follow the [local launcher guide](phase_8_5_2.md). Restart the launcher after upgrading
from 8.5.3 so FastAPI registers the new endpoints. Refresh the console and pair as a
presenter. A viewer can watch IEEE-CIS results and cannot submit requests. No migration
beyond 0008 is needed. The PaySim tab requires its own configured model and policy.

## Three demonstrations

1. Open **Transaction simulator**, **Single row**, **Use demo payment**. The preview
   reads validation offset 746. Check for `ieee_3405305` and 134.95 dataset units.
   **Replay payment** creates a fresh scenario. Watch the runner, worker and relay
   advance the counts. Select the transaction ID and choose **Retry at scoring API**.
   One duplicate appears, with the original prediction and just one scored payment.
   The retry goes directly to the duplicate handling code. It does not publish another
   ingestion message. A separate integration test also exercises broker redelivery.
2. Choose **Batch** and **Use demo cohort**. This selects validation rows 0 through
   1,023 at a target of 25 payments per second. Preview reads the first row only.
   A batch supports 1 to 10,000 payments at 1 to 50 per second on validation or test.
   Offsets start at zero. Invalid ranges cannot create a job. The dashboard lists
   the newest 100 decisions, so use the single-row preset for a stable inspection.
3. Choose **PaySim**. Enter aliases, an operation, recipient type, amount, starting
   balance and simulation hour (1 through 744, relative to the configured epoch).
   **Score payment** records a real PaySim decision and normal outbox event. The receipt
   shows model, policy and feature source. **Retry same payment** retrieves the stored
   decision. **New payment** keeps the inputs but uses a new transaction key.
   Demo aliases are hashed within the workspace. Their history persists. The PaySim
   receipt is local to the paired page, and the IEEE-CIS dashboard remains separate.

## API and consistency

All writes use the session cookie, matching Origin, presenter access and CSRF token.
An Idempotency-Key is required for writes that record a payment, scenario or retry.

| POST under /v1/console | Effect |
| --- | --- |
| /preview | Validate split and range, return first ID, amount, event seconds, split size and last offset |
| /scenarios | Create a canonical replay with count 1 for a single payment |
| /scenarios/{scenario}/transactions/{tid}/retry | Verify workspace and fingerprint, reuse the original decision, journal the retry and audit it atomically |
| /paysim | Use the PaySim scoring service with a transaction ID derived from workspace and key |

Preview exposes no historical outcome or feature vector. Simulation creates persistent
local records. Use demo aliases only. A repeated key with a conflicting PaySim request
or a different target in the same IEEE retry scenario returns a conflict. Retrying
with a new key represents a new attempt. Neither workflow changes the active policy.

## Verification

Run from the repository root with the virtual environment active.

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming
python -m ruff check src scripts tests
```

The console suite creates a temporary PostgreSQL database and uses the local broker.
It tests the single demo payment, 32-payment replay, retries, failures, access controls,
range rejection, PaySim idempotency and schema parity. The JUnit report is under
`reports/phase_8_5_4`. For a browser check repeat the three demonstrations above,
including a range beyond the split and a payment with identical sender and recipient.
