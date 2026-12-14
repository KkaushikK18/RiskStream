# Phase 8.5.12 | Model release and governance

Open **Releases** in the [operations console](http://localhost:8000/console).
A paired viewer or presenter can inspect the evidence. The release view
covers the selected dataset across runs. Moving the simulation clock or
switching payments does not change deployment history.

## Presentation walkthrough

1. Select **IEEE-CIS → Rollout history**. Identify the baseline model and
   policy. With no active rollout, the baseline handles all new payments.
   If there is history, select a generation to see the paired results and
   rollback reason. The header continues to describe the current configuration.
   Use **Refresh status** to return to current evidence. After one minute the
   page warns that the snapshot is stale.
2. Open **Model evaluation**. In the project database, evaluation 1 compared
   85,429 historical payments including 2,994 frauds over days 152–181.
   The challenger increased policy cost by 6,231.85 units (2.18%). The gate
   required at least a 1% reduction. The one-sided 95% lower bound on savings
   also fell below zero. The two failed gates explain why the champion stayed.
   These costs use the project's policy assumptions. This evaluation is
   separate from the current replay. A fresh database may have no evaluation.
3. Open **Isolated rehearsal → A · Capacity block**. A test-only amount-aware
   policy sent 10 of 100 payments to review. The baseline sent three. At a
   3% review limit, even 93% decision agreement could overload analysts.
   Shadow scoring left every customer-facing decision with the baseline.
4. Choose **B1 · Shadow**. A separate approved routing fixture collected
   100 paired decisions. It exercises rollout mechanics and makes no claim of
   better fraud detection. Neither test fixture is the rejected challenger.
5. Choose **B2 · Canary**. At 1% configured traffic the test deliberately
   selected one eligible payment. One observed canary decision cannot estimate
   traffic share or model quality.
6. Choose **B3 · Rollback**. An operator restored baseline routing for new
   payments. Retrying the original payment retained its canary decision,
   preventing a second, conflicting result.

## Reading the evidence

The authenticated GET endpoint `/v1/console/releases/{dataset}` accepts
`ieee_cis` and `paysim`. The optional positive `generation` selects a
deployment belonging to that dataset. The selector lists the latest 50.
The latest applicable offline comparison is independent of the selected
generation. When a different candidate model is loaded the query filters
by challenger version. A baseline mismatch is flagged.

The serving process checks named policy approval. A changed model also
requires matching evaluation, thresholds and promotion evidence. Each stage
from shadow through 1%, 5%, 25% and 100% needs 100 healthy pairs before
advancing. The guard checks candidate errors, latency above 100 ms, review
capacity and score distribution shift (KS above 0.20). It uses the latest
100 attempts. Generation totals can cover a longer period. Precision, recall
and cost use mature labels only. Flagged payments include review and decline.

This console route is read-only and uses no-store responses. It exposes
aggregate results and version identifiers. Deployment writes remain in the
[operator workflow](phase_8.md). PaySim has its own history and no IEEE-CIS
rehearsal.

## Reproduction

Run with the project virtual environment, local services and validation
artifacts configured as in Phase 8. Run the suites sequentially because
release checks enforce wall-clock latency limits.

```powershell
python -m scripts.validate_lifecycle --release
python -m scripts.validate_lifecycle --console
python -m pytest tests/api tests/storage tests/streaming tests/unit/test_drift.py -q
```

The release integration test records aggregate snapshots in
`reports/phase_8/<validation-run>/rehearsal.json` using disposable state.
The bundled [recording](../src/riskstream/console/release_rehearsal.json)
comes from run `riskstream_validation_b4eb148d5eb54197abef495504418484`.
Review output before replacing the bundled copy. Browsing a step only reads
the recording. Missing or unreadable recordings leave live data available.
Console JUnit results appear in `reports/phase_8_5_12/<validation-run>/checks.xml`.
