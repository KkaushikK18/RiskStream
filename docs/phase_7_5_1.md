# Phase 7.5.1 — IEEE-CIS online serving feasibility

**Audit complete, 12 December 2026.** Proceed with real-time inference on historical IEEE-CIS events. A replay producer can supply the joined, anonymized fields. RiskStream can derive the selected feature vector and score each event as it arrives. The source data cannot establish how Vesta computed its proprietary fields or whether they would be available at authorization time for a new payment. A new merchant integration needs a compatible upstream feed or a separately evaluated model.

This audit extends the offline scope of [ADR 0011](decisions/0011-ieee-cis-offline-dataset.md) with a proposed replay path. The current service still accepts PaySim-format transactions. The contracts below are design proposals for implementation in 7.5.2 onward.

## Reproducible evidence

Run `venv\Scripts\python.exe scripts/audit_ieee_serving.py` from the repository root in the installed local environment. The [probe](../scripts/audit_ieee_serving.py) needs the local validation split, saved feature table, encoders and V selection under `data/processed/ieee_cis/features/vieee-1.1.0`, plus the trusted local candidate and policy referenced in the script. It reads validation only, with no training, registration or database writes.

| Check | Result |
|---|---|
| Candidate | `20261124083727-ieee_cis-lightgbm_no_behavior`, feature set `no_behavior` |
| Policy | `policy-ieee-1.1.0-20261206070229.json`, unapproved, allowed for this local probe |
| Schema and encoder hashes, first 16 hex digits | `7f95e523b0c11a8b` and `f6ee74c321b83a76` |
| Input | First 512 chronological validation rows, 116 with identity and 396 without |
| JSON round trip | 375 source fields plus transaction ID. Largest compact sample 4,669 bytes before envelope, below the current 16,384-byte HTTP limit |
| Feature parity | 512 × 407 = 208,384 float32 entries matched including missing positions |
| Probability and decision parity | Maximum absolute batch difference 0.0. 491 APPROVE, 12 REVIEW, 9 DECLINE |
| Single-event path | First ten plus first example of each decision, deduplicated. 11 passed through individual transformation and LoadedModel.predict_one, absolute tolerance 1e-12 |
| Precision risk | 7,748 of 83,654 validation amounts differed from two-decimal rounding by more than 1e-8 |

The reference is the persisted offline validation feature table scored by the same calibrated bundle. The input starts from canonical joined records, excludes fraud truth and identifiers from model inputs, passes through strict JSON, derives day from event time and applies saved transformations. This checks serialization and model compatibility. The small chronological sample leaves rare categories, full payload size, transport, throughput and service recovery to later checks. The probe uses known valid data and a typed projection. A public request validator must explicitly reject unexpected fields.

## Feature inventory

The [registry](../src/riskstream/features/ieee_cis.py) defines the complete ordered list via `IEEERegistry.load().schema_dict("no_behavior")["features"]`. The probe checks exact order against bundle metadata. The full set has 442 features. This champion excludes 35 UID history and novelty features. Its entire selected vector is accounted for below.

| Registry group | Count | Serving source or transformation |
|---|---:|---|
| transaction | 3 | Preserve source amount, derive log1p and cents using existing expressions |
| time | 2 | Relative hour and weekday from event_time_s and derived day |
| card_address | 8 | Nullable numeric card, address and distance values |
| vesta_counts | 14 | Supplied C fields |
| vesta_timedeltas | 15 | Supplied D fields |
| vesta_match | 8 | Supplied match flags mapped T/F/missing to 1/0/null |
| vesta_v | 281 | Selected from 339 upstream V fields using saved selection |
| identity | 24 | Join-presence flag plus 23 numeric identity attributes |
| category_code | 23 | Saved vocabulary rank, including rare/unseen fallback |
| category_freq | 29 | Saved frequencies for 23 categorical and six numeric keys |
| **Total** | **407** | **318 marked offline-only by the registry across the four Vesta groups** |

Replay must supply the source values for those 318 outputs. Preserve the original registry flags and schema hash. Keep the distinction between a missing field and an explicit null. The adapter's identity flag comes from join membership, so inferring it from populated identity values is unsafe. Use the implementation in `encoding_exprs` when comments differ. Unseen codes use vocabulary length, unseen frequencies use zero, and missing keys use the saved sentinel behavior. Keep JSON null at transport and persistence boundaries and convert to model missing values at projection. Reuse the existing expressions and alias mapping in both paths. Avoid rebuilding lookup tables per payment. Benchmark the single-row path before selecting batching or caching.

## Integration decisions and risks

| Boundary | Existing dependency | Proposed change and acceptance condition |
|---|---|---|
| Startup and artifacts | `api/main.py` loads one registry, model and policy. Compose mounts models while IEEERegistry reads from processed data. | Configure explicit per-dataset runtimes. Package encoders and V selection read-only next to the corresponding bundle or mount a minimal artifact directory. Validate schema, feature order, feature set, policy ownership and approval mode at startup. Report readiness per dataset. A missing IEEE artifact must leave PaySim usable. |
| Scoring | `api/schemas/scoring.py` and `inference/predictor.py` assume sender, destination, balances, rounded amount and hourly steps. | Preserve POST /v1/score. Add a versioned IEEE replay route with scorer auth, server-selected runtime, strict field types and size limits. Share hashing, calibrated prediction, decision policy, retry handling and atomic persistence. Reject labels, precomputed scores and unsupported feature sets. |
| Features | PaySim uses Redis primitives and PostgreSQL fallback. IEEE row inputs already carry upstream features. | Keep PaySim history logic intact. Use a distinct source such as ieee_replay for the selected model. Reject history-dependent IEEE bundles until their point-in-time history provider passes parity. |
| Storage | `storage/models.py` requires PaySim fields, unique transaction ID, NUMERIC(18,2) and a restricted prediction source. | Use an additive migration with a dataset discriminator defaulting existing rows to PaySim-compatible behavior, conditional PaySim constraints and an IEEE detail table keyed to the common transaction. Preserve original IEEE amount precision and event seconds. Extend the source constraint. Scope all history, backfill, cleanup and bootstrap queries before admitting IEEE rows. Verify migrations on populated data. |
| Identity and retries | Transaction IDs are globally unique and prediction roles are unique per transaction. | Keep legacy IDs. Issue stable namespaced IEEE IDs within the 64-character limit from scenario ID and source ID. Store the original ID separately. Retry the same scenario with the same ID and canonical payload digest, return 200 on identical retry and 409 on conflict. New scenario IDs isolate reruns. Never include delivery timestamps in the digest. |
| Streaming | `streaming/replay.py` uses step barriers and destination keys. Consumers parse PaySim fields and call /v1/score. | Add versioned IEEE ingested/scored topics, route the worker to the IEEE endpoint and key by stable replay transaction ID. Preserve at-least-once handling and dead letters. Keep IEEE events out of the PaySim Redis consumer. Use durable scoring completion counts for replay progress. Partition order alone cannot establish global simulated time. |
| Labels and clock | `labels/sender.py` filters by step. The label service checks wall time. | Reuse the IEEE clock in `monitoring/performance_sources.py`. Event time = simulation epoch + (event_time_s − 86400) seconds. Retain wall-clock receipt separately. Persist a monotonic scenario clock. Advance past a batch only after scoring completes. Simulated labels use a restricted sender and scenario clock, ordinary label validation keeps its wall-clock checks. |
| Monitoring and ML lifecycle | Current IEEE performance and drift sources read offline files. Retraining uses matured dataset truth. | Add a persisted replay source filtered by scenario, model, policy and role. Keep full truth in the evaluation path only. Preserve 720-hour maturity, unknown declined outcomes and existing drift sample guards. Identify offline retraining explicitly until its input lineage can be traced to a replay. |
| CLI and operations | Existing replay, parity and label commands assume PaySim. API metrics and queue-limit setup assume one active model. | Add explicit IEEE dataset and scenario arguments. Scope queue limits, readiness and dashboard queries by dataset and model. Avoid transaction IDs in Prometheus labels. Check memory with both runtimes under the local container limits. |

## Frontend contract for the live journey

Proposed scenario controls include start, pause, resume, advance time and status. The console needs an ordered event feed with a resumable cursor and a transaction detail query. Each stage carries dataset, scenario ID, transaction ID, trace ID, stable event ID, stage, outcome, event time, processing timestamp and measured duration where available. Store model, feature and policy versions, exact policy artifact digest, thresholds, calibrated score, decision, source and fallback reason with the prediction.

1. Publish an allowlisted event from the canonical joined row. Keep fraud labels outside the scoring topic, API, trace and input digest.
2. Correlate worker receipt, validation, feature computation, prediction, policy decision and committed persistence. Emit committed status only after commit. Record retries as attempts. Missing telemetry appears as unknown.
3. Expose the returned decision and a separate counterfactual policy comparison using the same score. Analyst actions, subsequent labels and simulated truth have distinct provenance. Hide future outcomes until the scenario clock reaches label time.
4. Link a payment to its evaluation cohort. Performance, drift, retraining and release gates describe populations. The existing rejected challenger stays rejected. A successful canary demonstration requires an eligible candidate and Phase 8 controls.

## Implementation sequence and exit checks

- **7.5.2–3** — Introduce runtime selection and a shared row projection. Start with one canonical IEEE event and the existing PaySim regression suite. Verify null-heavy rows, unknown categories, absent identity, day boundaries, sub-cent amounts and schema mismatches.
- **7.5.4–6** — Add strict API, migration and stream worker. Exercise actual HTTP through PostgreSQL and Redpanda, concurrent retries, conflicting payloads, restart recovery, event isolation and old PaySim history. Validate final envelope size across validation data.
- **7.5.7–9** — Correlate lifecycle events, simulation clock, labels and monitoring. Verify no future information appears when paused or resumed. Reconcile counts with durable rows and offline reporting on the same window.
- **7.5.10** — Compare all selected features and decisions against offline references across representative windows through the real service. Measure latency, memory and backlog. Recheck PaySim parity and Redis failure recovery. Record gaps before rollout work.
