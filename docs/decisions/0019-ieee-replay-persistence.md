# ADR 0019 — Scenario-scoped IEEE-CIS persistence

Accepted for Phase 7.5.5. Supersedes the shared transaction table proposal in the feasibility audit.

The existing transaction table requires PaySim account fields and two-decimal amounts. Its
history, Redis rebuild, label and cleanup code assumes hourly steps and globally unique IDs.
Migration 0004 adds a dedicated table to avoid changing those invariants or rewriting the backfill.

Each replay record stores its submitted fields, original event seconds, a PostgreSQL NUMERIC
amount without a fixed scale, submitting actor, model features and original decision snapshot.
The snapshot includes thresholds, versions and timings. The HTTP input uses the same numeric
precision as canonical IEEE-CIS data. Storing both fields and features increases storage consumption.
The reader endpoint exposes transformed features and excludes the raw field map.

The scenario and source transaction ID form the unique key. A sorted JSON digest distinguishes
retries from conflicts. Scoring occurs outside the write transaction. Concurrent first submissions
can compute more than once. INSERT ON CONFLICT selects one durable winner. Only the winner
writes the outbox event, in the same commit. A failed commit produces no successful decision.

The event key hashes the pair with a slash separator excluded by the identifier grammar.
The payload uses source_transaction_id to avoid PaySim cleanup by transaction_id. The
dedicated topic isolates replay results from the PaySim Redis feature consumer. Existing
at-least-once relay semantics apply. Consumers should deduplicate by event_id.

Use the [API guide](../api.md#ieee-cis-http-replay) for setup and retry behavior. A downgrade
to 0003 drops the replay table and leaves the shared outbox intact. Preserve any required
history and reconcile pending events before downgrading. Future IEEE labels and shadow
predictions should reference the replay row ID, preserving the original decision.
