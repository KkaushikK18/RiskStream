# Phase 8.5.3 Operations command centre

Follow the [launcher and pairing guide](phase_8_5_2.md). The native HTML console
runs inside FastAPI with no separate frontend server or external assets.

## Capstone walkthrough

1. Pair a presenter at [the console](http://127.0.0.1:8000/console).
2. Choose **Transaction simulator** then **Batch**, validation, offset 0, 100 payments at 2 per second.
   This is historical IEEE-CIS data processed by the live stack.
3. Pause while payments are moving. In-flight scores and deliveries can still finish.
   Explain the difference between published payments, committed decisions and relayed results.
4. Select a transaction ID. Compare the predicted probability with the action.
   Show its model, serving role, policy, trace ID and journal position.
5. Resume. Refresh after completion and compare the decision totals with Scored.
   Actual policy outcomes depend on the sample. A decline is not a confirmed fraud.
6. Check the system panel. API readiness includes PaySim dependencies. IEEE-CIS model
   status is separate. Health refreshes every 15 seconds. The worker and broker have
   no dedicated probes here. Use pipeline progress and checkpoint times to investigate delays.

## Reconciliation

GET `/v1/console/scenarios/{scenario}/overview` checks workspace ownership for both
presenters and viewers. It reads decision commits through the captured job cursor in
batches. It rejects incomplete decision history and returns counts, ten probability
bins and up to 100 recent decisions. Bins include their lower edge and exclude their
upper edge except that the final bin includes 1.0. The query cost grows with scenario
history. It runs on opening or refreshing a scenario, never for each event.

The stream restores the latest 100 checkpoints. Only newer committed decisions change
the histogram and action totals. A gap triggers another snapshot. Duplicate deliveries,
relay retries and delayed outcomes never add a decision. The table filter applies only
to the latest 100 decisions. Scenario selection covers the 100 most recently updated jobs.
The inspector shows the stored decision. Full lifecycle trace navigation comes later.

## Verification

Run the isolated integration suite with `python -m scripts.validate_lifecycle --console`.
Run `python -m pytest -q tests/api tests/storage tests/streaming` for regression coverage.
The overview tests cover workspace isolation, a viewer, 102 decisions, histogram edges,
activity limits, retries and a delayed label. The integration case checks a 32-payment
replay through PostgreSQL and Redpanda with a duplicate and failed relay attempts.
