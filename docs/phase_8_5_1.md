# Phase 8.5.1 · Interactive RiskStream Operations Console

**Planning baseline · 13 December 2026**  
[Open the offline prototype](console/prototype.html) · [API reference](api.md) · [Release controls](phase_8.md) · [Validation evidence](phase_7_5_10.md)

## The capstone demonstration

Can a reviewer change a decision rule, see its operational consequences, and explain why the system kept the existing model? Keep one payment visible as the audience moves from an individual decision to a population and finally to deployment evidence.

The HTML walkthrough is a standalone planning artifact. Open it locally in a browser. It contains precomputed figures, including the outcome in its source. Do not connect this fixture to a live console or use its hidden states as an access control. The future application must receive only information available at the current scenario time.

### Five-minute presenter script

| Time | Presenter action | What the reviewer should see |
|---|---|---|
| 0:00 | Start a fresh IEEE validation replay, offset 0, count 1,024. For a short presentation, prepare the cohort in advance and clearly label the recorded steps. | Dataset, scenario, replay progress and connection status. Select the target as soon as it commits. |
| 0:45 | Pin payment `ieee_3405305` at zero-based offset 746. | Amount 134.95 in dataset units, 407 inputs to the model, calibrated probability 37.86%, original REVIEW. |
| 1:30 | Ask the reviewer to change the review cutoff from 14.72% to 40%, then to 10%. Keep decline at 43.95%. | The first change would approve this payment. The second creates 52 reviews versus 24 originally and exceeds the 3% capacity. Neither changes the stored decision. |
| 2:30 | Return to the original path. Set the clock to the final event, then one and two hours later. | Released labels progress from 7 to 8 to 9. Only at the two-hour checkpoint does this payment show simulated analyst-confirmed fraud. |
| 3:15 | Advance to 30 days after the final event. | 32 labels released, 1,024 mature payments. Explain the difference between maturity and coverage. Show observed precision and recall and identify unknown decline outcomes. |
| 4:00 | Inspect the matched cohort and open release evidence. | Feature drift can coexist with stable score PSI. Show the rejected challenger and a separate amount-aware rehearsal that exceeded capacity. Finish with the baseline retained. |

The initial scenario clock uses the last payment in the selected batch. This payment occurred on 2 May 2026 at 12:24:46 UTC in simulated time. The batch ends at 15:12:44 UTC. The simulated label arrives at 17:00:59.748245 UTC. Use absolute elapsed seconds 0, 3600, 7200, 86400 and 2592000. Restarting a real walkthrough creates a fresh scenario. Never rewind an existing server clock.

### Numerical fixture and provenance

The prototype uses the first 1,024 rows of the validation feature table, model `20261124083727-ieee_cis-lightgbm_no_behavior` and policy `ieee-1.1.0` from [the serving probe](../scripts/audit_ieee_serving.py). For each stored probability p, count review when review ≤ p < decline. The selected score is 0.37862285253546224. The original cutoffs are 0.14721209349419356 and 0.43954961731553316. Round for display only.

| Review cutoff (%) | 5 | 10 | Original | 20 | 25 | 30 | 35 | 40 | 43 |
|---|---|---|---|---|---|---|---|---|---|
| Reviews | 100 | 52 | 24 | 11 | 5 | 4 | 2 | 0 | 0 |

Use the [label simulator](../src/riskstream/labels/process.py) with original decisions and the configured epoch for offline verification only. Cohort observed metrics are from the mature validation window. The release rehearsal uses a different 100-payment sample. An alternative approval would not necessarily lead to the same observable outcome. Do not claim prevented loss or causality.

## Product structure

Use one console shell with five destinations. Guided mode links to the same screens the operator uses. A dashboard-first overview is useful for everyday operations. For presentations, start with the pinned payment because it gives each later chart a clear question.

| Destination | Primary interaction | Required states and boundaries |
|---|---|---|
| Operations | Select scenario, start a canonical replay, inspect processing counts and queue health | Idle, starting, running, pausing, paused, draining, completed, failed. Separate published, committed, duplicate and dead-letter counts. |
| Investigation | Select payment, inspect timeline and retry attempts, request an explanation, open a case | Pending, committed, delayed relay, recovered, legacy, unavailable. Distinguish the policy reason from feature attribution. Keep analyst actions separate from simulated labels. |
| Policy lab | Compare original and proposed thresholds on the identical payment and population | Restore, invalid thresholds, over capacity, partial cohort, unsupported amount-aware policy. Never mutate production policy. |
| Performance | Advance the scenario clock, inspect coverage, maturity, cost and drift | No clock, unknown outcomes, immature metrics, insufficient rows, measured shift. Label the unit, time and denominator for every value. |
| Releases | Compare generations, paired evidence, review share, gates and rollback history | No candidate, shadow, blocked, canary, reverted and stale status. Read-only by default. Guided rehearsals cannot invoke deployment commands. |

### Visual specification

- Desktop at 1366 × 768 or larger is the primary presentation surface. A persistent header holds dataset, scenario, simulation time, connection freshness and a conspicuous LIVE, RECORDED or REHEARSAL label. Never equate an open connection with live scoring.
- In an investigation, use a 320 px pinned decision panel and a flexible evidence area. Provide a compact step bar. Below 800 px stack the panels, keep a short transaction summary and let tables scroll within their region.
- Use deep navy #122D38, paper #F3F6F5, green #086958, amber for review and labelled red for declines or failures. Keep all states understandable without colour. Use tabular numerals, visible focus, labelled native controls and concise announcements for selected-payment changes. Do not read every incoming event aloud.
- Keyboard and pointer actions must match. Support reduced motion and pause presentation playback separately from pausing the producer. Do not slow down backend processing to make a timeline readable.
- Unknown is distinct from zero. Never invent commit times, model reasons, broker acknowledgement times or investigator identities. Show the most recent successful refresh and disable state changes when disconnected.

## Proposed implementation architecture

Use React, TypeScript and Vite for the browser, with a same-origin FastAPI console layer. This is a proposed implementation choice. No frontend framework or additional service is required to run the prototype. Reuse PostgreSQL for durable scenario state, Redpanda for scoring, and the existing worker and relay. Avoid a second independent scoring implementation.

```mermaid
flowchart LR
    UI[Browser console] -->|commands and snapshots| C[FastAPI console routes]
    C -->|resumable SSE| UI
    C -->|scenario jobs and event journal| DB[(PostgreSQL)]
    P[Replay runner] -->|claim jobs| DB
    P --> K[Redpanda]
    K --> W[Scoring worker]
    W --> A[Existing scoring API]
    A --> DB
    DB --> R[Outbox relay]
    R --> K
    C -->|reads and authorised clock actions| A
```

Keep ingestion and relay topics independent. A console subscriber must not consume messages from a scoring or feature-updater group. In the first implementation, emit durable checkpoints, including queued, broker acknowledgement, committed trace, publication, and outcome release. The existing trace is written at score commit. Display validation, feature preparation, inference and policy as recorded substeps. To expose individual pre-commit steps later, instrument them separately with an explicit provisional status.

### Access and isolation

- Browser sessions use same-origin, HttpOnly cookies and CSRF protection on writes. Keep scorer, reader and labeler keys on the server. Do not expose API keys in bundles, browser storage, EventSource URLs, diagnostics or exports.
- Viewer reads authorised scenarios. Presenter operates only rehearsal scenarios. Analyst manages case records. Deployment operators continue using the Phase 8 CLI. These console permissions require server-side implementation beyond the existing API key roles.
- Bind selection to dataset, scenario ID and transaction ID, with trace ID for correlation. Reset subscriptions and queries on a switch. Do not merge PaySim IDs with IEEE IDs. PaySim keeps its existing history, labels and feature-source diagnostics. Hide unsupported scenario-clock actions.
- A custom PaySim payment may use its validated form. IEEE replay must select a canonical row. A hand-edited IEEE input cannot inherit historical truth or join the original monitored range.
- Record who changed a case or clock, when, and why. Never put raw feature vectors, ground truth, future schedules or unrestricted model files in the event feed.

## Backend audit and next contracts

| Available today | Constraint | Proposed integration |
|---|---|---|
| GET /health/live, /health/ready and /health/models/{dataset} | Readiness and per-model availability differ | Display partial outages per dataset and prevent unsupported actions. |
| POST /v1/score and /v1/ieee-cis/score | Direct HTTP skips broker stages | Use the streaming replay producer for the main demonstration and mark direct scoring separately. |
| GET /v1/ieee-cis/transactions, detail and /timeline | Scenario query required. Timeline exists after commit. History is newest first. | Load a snapshot, then reconcile updates by trace and attempt. Never use history pagination as an event cursor. |
| GET and POST /v1/ieee-cis/scenarios/{id}/clock | Requires a complete verified range. Count is cumulative, elapsed_s absolute. | Enable after commit reconciliation. On 409 reload the range, retain the last known time and explain the conflict. |
| GET /v1/ieee-cis/scenarios/{id}/monitoring | Minimum 1,000 rows for drift, 200 mature rows for weekly performance. | Pass transaction ID and served role. Distinguish no sample, insufficient sample and mixed-version conflict. |
| GET /v1/rollouts/{dataset} | Status and historical generation only | Display real configuration and the reason for a block. Mark any separate rehearsal explicitly. |
| Replay CLI, worker and outbox | No browser job control, pre-commit feed or durable presentation cursor | Add the following console contracts in 8.5.2. |
| Offline label simulation and decision policy | No case workflow, explanation service or policy comparison API | Add separate read-only comparison and explanation routes, plus audited case actions in 8.5.6–8. |

### Phase 8.5.2 contract proposal

All paths below are **planned** under `/v1/console`. They do not exist today.

| Method and path | Contract |
|---|---|
| POST /scenarios | Accept dataset, split, offset, count and a bounded replay rate. Validate the canonical range before creating an idempotent job. Return 202 and a server-generated scenario ID. |
| GET /scenarios/{id} | Return state, progress counters, freshness, owner-visible actions, last error code and snapshot cursor from one consistent read. |
| POST /scenarios/{id}/pause or /resume | Require expected state revision and idempotency key. Stop new sends at a checkpoint. In-flight messages may still commit. |
| GET /scenarios/{id}/events | Server-sent events with an increasing per-scenario cursor. Accept Last-Event-ID, heartbeat, reconnect and replay after cursor. Expired cursor requires a fresh snapshot. |

Proposed event example, with illustrative identifiers only:

```json
{
  "schema_version": 1,
  "cursor": 48,
  "event_id": "demo-48",
  "dataset": "ieee_cis",
  "scenario_id": "demo",
  "transaction_id": "ieee_3405305",
  "trace_id": "<stable trace identifier>",
  "attempt_id": "<delivery identifier>",
  "kind": "decision_committed",
  "status": "completed",
  "recorded_at": "<UTC observation time>",
  "event_time_s": 10585486,
  "duration_ms": null,
  "details": {"decision": "REVIEW", "role": "champion"}
}
```

Allocate cursor numbers under a scenario row lock so concurrent commits cannot create replay gaps. Journal durable changes with the corresponding write. Deduplicate repeated deliveries by event ID, preserve retries with distinct attempt IDs, and handle events arriving before earlier stages. For a slow browser, bound buffers and reconnect from the last applied cursor. On timeout after a write, reconcile by idempotency key before retry. A replay worker crash can resend the last batch. Reuse the existing transaction fingerprint and unique constraint.

## Build sequence and exit tests

| Phase | Exit evidence |
|---|---|
| 8.5.1 Planning | API inventory, walkthrough, architecture, risk register and interactive offline rehearsal. |
| 8.5.2 Backend and events | Start, pause, resume, reconnect and restart a job. Prove no lost committed payments, cross-scenario events, unauthorised commands or early outcomes. |
| 8.5.3 Command centre | Render live health, progress, pending and failed states. Reconcile counts after browser refresh. |
| 8.5.4 Transaction simulator | Replay one row and a batch, handle bad ranges and duplicates, support PaySim separately. |
| 8.5.5 Lifecycle | Match the stored trace and broker status. Verify missing and delayed evidence, retry history and keyboard navigation. |
| 8.5.6 Explanation | Use the exact version and stored vector. Verify attribution math and distinguish raw model margin, calibrated probability and policy rationale. |
| 8.5.7 Policy lab | Reproduce the threshold table above. Preserve original decisions, labels and version IDs. |
| 8.5.8 Cases | Assign, resolve and reopen a case with history, permissions and conflict checks. Never overwrite labels. |
| 8.5.9 Simulation time | Demonstrate the one-hour and two-hour outcome boundary, restart recovery and rejection of rewind. |
| 8.5.10 Performance | Reconcile 1,024 payments with SQL and the offline observed report. Show unknown costs accurately. |
| 8.5.11 Drift and retraining | Exercise both sides of the sample guard. Distinguish investigation signals from completed offline runs. |
| 8.5.12 Release control room | Show real rejection and an isolated approved fixture with rollback. No deployment writes from guided mode. |
| 8.5.13 Guided demo | Complete the script without terminal switching. Provide an explicitly recorded fallback for outages. |
| 8.5.14 Integration | Run browser, access-control, keyboard, reduced-motion, reconnect, isolation and end-to-end tests. Record browser timing and memory baselines for Phase 9. |

### Risks to track before load testing

The largest risks are future-label leakage, treating partial traces as completed, simulation controls affecting real deployments, and unbounded event rendering. Use server-side time gates, durable evidence, separate operator privileges and a bounded visible list. Phase 9 should measure concurrent viewers, reconnect bursts, dropped or repeated stages, event-to-screen delay, browser heap growth, and the additional scoring cost of event capture.
