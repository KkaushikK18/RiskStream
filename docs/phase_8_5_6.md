# Phase 8.5.6 Explainable AI and decision explanation

## Present the result

Start the [local console](phase_8_5_2.md) with the current code and pair as a presenter.
Choose **Transaction simulator**, **Single row**, **Use demo payment**, then **Replay payment**.
Keep automatic lifecycle opening enabled. After commit choose **Explain decision**.
Viewers can open the same payment from the scenario lookup. No new migration is required.

[View the browser capture](console/decision-explanation.png). This capture used an isolated
API with the real IEEE-CIS model and an HTTP scoring request. The separate integration
test exercises the broker and relay.

The reference payment is `ieee_3405305` at validation offset 746, amount 134.95.
With model `20261124083727-ieee_cis-lightgbm_no_behavior` the four questions to ask are

1. **Which inputs moved the model?** The largest positive contribution came from
   `card1_freq` (+1.1164). The largest negative one came from `day_of_week` (-0.2914).
   Expand a bar to see the registry description, group, missing status and contribution.
   IEEE-CIS anonymizes many inputs. Avoid inferring a customer's identity or intent.
2. **How do we know the breakdown is complete?** Open **Verify the calculation**.
   The baseline margin of -8.55002731 plus the 407 signed contributions (about
   +8.80274566) yields a margin of 0.25271836. The leading view shows up to four
   drivers in each direction. The remaining total includes all hidden features.
3. **What probability did the policy use?** LightGBM's binary score was 56.28%.
   The saved sigmoid calibrator mapped it to 37.86%. The bar lengths use raw margin
   units. Adding them to the probability as percentage points would be incorrect.
4. **Why REVIEW?** The probability reached the 14.72% review cutoff and stayed below
   the 43.95% decline cutoff. This explains an operational choice. The actual fraud
   outcome remains unknown until separately released by the simulation clock.

Use the direction filter, search by name or group, and select **All features** to
inspect the full vector of contributions. Use **Lifecycle** to return to the same
payment. Selecting another payment clears previous results. The walkthrough pauses
during explanation, while replay and relay processing continue.

## Implementation and limitations

The authenticated read-only endpoint is
`GET /v1/console/scenarios/{scenario}/transactions/{tid}/explanation`.
It checks owner and queue membership before reading a committed IEEE-CIS result.
The database connection is released before TreeSHAP work. No raw payment fields,
raw vector values, outcomes or credentials are returned. The response is marked
no-store. Repeated explanations cannot publish scores or create retry records.

The serving process computes a SHA-256 digest of the IEEE model, calibrator and
metadata files at load time. New scoring traces record this digest and an ordered
float32 vector digest in the original audit transaction. Missing values are restored
as NaN. The explainer reuses the corresponding loaded champion or configured canary,
checks the model and feature versions and compares both fingerprints when present.
It creates an independent LightGBM booster lazily and serializes attribution requests.
The first explanation can take longer. No retraining or external explanation service
is required. The UI keeps the result only while that payment is open.

The sum of the base value and all LightGBM pred_contrib values must agree with an
independent raw-score prediction within 1e-6 absolute or 1e-7 relative tolerance.
The calibrated score must match the original within 1e-9. Missing or incompatible
artifacts, incomplete vectors, mismatched fingerprints and failed numerical checks
prevent display. For older records without hashes the UI explicitly reports weaker
version and probability verification. It cannot prove byte identity for those records.

Threshold decisions use the stored cutoffs at full precision, with equality moving
to the higher action. Amount-aware canaries use the original cost snapshot and
payment amount. When historical cost parameters are missing the console shows the
saved decision without reconstructing costs. This view concerns committed IEEE-CIS
LightGBM payments. PaySim retains its independent receipt. Changing cutoffs and
evaluating cohort effects belongs to Phase 8.5.7.

## Verification

Run these commands from the project root in the activated environment.

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming
python -m ruff check src scripts tests
```

JUnit evidence is written under `reports/phase_8_5_6`. The console tests cover scope,
pending scores, threshold equality, cost-based decisions, mismatched artifacts,
missing inputs, reconstruction failure, real-model parity, retry stability and
unchanged scenario counters. For manual browser verification repeat the four questions
above, search for `card1_freq`, switch directions and return to the lifecycle.
