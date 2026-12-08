# ADR 0014: Simulated delayed labels

Status: accepted (Phase 7, part 1)

## Context

In production the outcome of a payment is learned late and unevenly: chargebacks arrive days or weeks after the
payment, analysts resolve reviews within hours, and the outcome of a blocked payment is never observed. Phase 7
measures model performance from such labels, so the simulation has to reproduce those properties, or the
monitoring code is only tested against an unrealistic world. The labels are simulated from the datasets' own
fraud columns; they are not real chargebacks.

## Decisions

1. **What the system sees depends on its decision** (`configs/labels.yaml`):
   APPROVE fraud returns as a chargeback after a random delay; APPROVE legitimate is never labelled (no news is
   treated as legitimate once the payment has aged); REVIEW is resolved by an analyst in both directions, who stop
   `review_fraud_catch_rate` of fraud (read from the cost policy, so the two assumptions cannot drift apart) and the
   rest return as chargebacks; DECLINE is never labelled, because the payment never happens.
   Labelling every payment was rejected: it would hide the selection bias that makes real performance hard to measure.
2. **Random, seeded, per-dataset delays** (decided with you): a lognormal distribution (a long tail), truncated to
   bounds by rescaling the uniform instead of clipping, so no artificial mass sits at the bounds. PaySim in hours,
   IEEE-CIS in days. Fixed delays are used only as test fixtures.
3. **Determinism per payment.** Randomness is `blake2b(seed:purpose:transaction_id)`, not a random-number stream, so a
   payment has the same delay and outcome in any batch, order or run. Resends are therefore idempotent, and the
   values are pinned in a test (Polars' own hash is not stable across versions, so it is not used).
4. **`label_time` is the simulated "known at" time**; `available_at` is the server's real receipt time and means
   nothing in a simulation that replays weeks in minutes. All monitoring uses `label_time`. `--as-of-step` moves the
   simulated clock and delivers only labels known by then.
5. **Delivery goes through `POST /v1/labels`**, not straight into the database, so labels get the same validation,
   idempotency (200 on an identical resend, 409 on a conflict, never an overwrite), audit event and outbox event as a
   real labeler's. The sender retries 429 and 503 with backoff and reports every other outcome.
6. **A dedicated `label-sender` key with only the `labeler` role.** It cannot score or read (checked: 403), instead of
   reusing the demo key that has all three roles.

## Consequences

- The PaySim model is perfect on the live steps (it declined exactly the 268 fraud payments), so PaySim yields
  almost no fraud labels: only analyst confirmations of legitimate payments. The performance, drift and retraining
  results must come from IEEE-CIS, where the model makes real mistakes.
- Declined fraud is never labelled, so recall can never be measured directly from labels. Part 2 reports what is
  observable and uses the dataset's truth as an oracle to quantify the bias.
- The delay distributions and the analyst speed are illustrative assumptions. Nothing computed from simulated labels
  describes real-world performance.