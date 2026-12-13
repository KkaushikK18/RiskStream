# Scoring API

## Dataset model runtimes (Phase 7.5.2)

The existing payment endpoint uses the PaySim runtime, including for synthetic bundles.
IEEE-CIS supports in-process prediction and durable HTTP replay scoring.

| Request | Meaning |
|---|---|
| `GET /health/models/paysim` or `GET /health/models/ieee_cis` | Artifact status only. HTTP 200 for loaded, 503 for disabled or unavailable. |
| `GET /v1/model?dataset=ieee_cis` | Reader key required. Shows the selected bundle and policy. Returns 503 if unavailable. |
| `GET /v1/model` | Defaults to PaySim. Unknown dataset selectors return 422. |
| `GET /health/ready` | Existing PaySim service readiness, including database and optional store. |

To enable IEEE inspection, set the three optional paths in [.env.example](../.env.example)
in the API process environment and restart it. Use the exact trained bundle and policy pair.
The feature directory needs `encoders.json` and `v_selection.json` from the matching feature build.
For Compose, stage those two files in `models/ieee-features/vieee-1.1.0/` and set
`IEEE_FEATURES_PATH=models/ieee-features/vieee-1.1.0` to use the read-only models mount.
Rebuild the API image after source changes. Keep all three settings empty to disable the runtime.
Partial configuration or incompatible files mark only that model unavailable. Both runtimes
respect the configured policy approval requirement. Loading IEEE artifacts does not activate
a deployment, promote a challenger or change the PaySim review limit.

## IEEE-CIS HTTP replay

Both endpoints require an `X-API-Key` with the scorer role. Enable the three IEEE paths above
before starting the server. The interactive OpenAPI documentation is at `/docs`.

- `GET /v1/ieee-cis/input-fields` lists the exact required keys for the active feature selection.
- `POST /v1/ieee-cis/score` accepts `scenario_id`, `transaction_id` and `fields`.
  Both IDs use the existing 1–64 character identifier format. The fields object contains the
  joined historical attributes, including original amount, event_time_s and has_identity.
  Omit training labels and derived day. Explicit nulls represent missing source values.

Example using the local validation split and a scorer key in the process environment:

```python
import os
import httpx
import polars as pl

with httpx.Client(base_url="http://127.0.0.1:8000", headers={"X-API-Key": os.environ["WORKER_API_KEY"]}) as api:
    names = api.get("/v1/ieee-cis/input-fields").raise_for_status().json()
    row = pl.read_parquet("data/processed/ieee_cis/splits/val.parquet",
                          columns=["transaction_id", *names], n_rows=1).row(0, named=True)
    event = {"scenario_id": "demo", "transaction_id": row.pop("transaction_id"), "fields": row}
    print(api.post("/v1/ieee-cis/score", json=event).raise_for_status().json())
```

HTTP 201 returns the two IDs, model, feature and policy versions, calibrated probability,
thresholds, risk level, decision, UTC scoring time and latency breakdown. The handler timer
covers transformation and prediction including policy evaluation. Network, queueing and
request validation and database operations are outside that timer.

Run `python -m riskstream.cli db-upgrade` and `python -m riskstream.cli topics-create`
before replay. A successful write commits the score and one outbox event for
`ieee_cis.scored.v1` together and returns `persisted: true`. The relay publishes asynchronously.
HTTP 200 indicates an identical retry with `idempotent_replay: true` and the original timings.
The request digest ignores object key order and preserves JSON numeric representations.
Changing fields for the same scenario and ID returns 409. Start a new scenario to rescore
with a different model. Invalid new payments return 422, oversized bodies 413 and unavailable
dependencies 503. Transaction IDs consisting solely of a single or double dot are reserved.

Use a reader key for both history endpoints. The scenario ID filters records within this
local simulation and does not confer access rights.

- `GET /v1/ieee-cis/transactions/{transaction_id}?scenario_id=demo` is the scoring response's
  Location. It returns the original prediction, amount, event seconds and model feature snapshot
  with nulls for missing values. A missing pair returns 404.
- `GET /v1/ieee-cis/transactions?scenario_id=demo&limit=20` returns predictions in descending
  insertion ID order. Supply the returned `next_cursor` as `cursor` for subsequent pages.

## IEEE-CIS event projection (Phase 7.5.3)

For an enabled runtime, project one joined canonical record before calling the calibrated model.

```python
runtime = app.state.runtimes["ieee_cis"]
pipeline = runtime.ieee_features
if pipeline is None or runtime.model is None:
    raise RuntimeError("IEEE-CIS runtime unavailable")
fields = {name: canonical_row[name] for name in pipeline.input_names}
features = pipeline.transform(fields)
probability, decision = runtime.model.score_one(features)
```

Use the allowlist at the trusted replay producer. At the receiving boundary pass the complete
field map to the transformer so extra fields are rejected. Keep the transaction ID and scenario
metadata in the envelope. Exclude outcomes entirely. Supply explicit nulls for unavailable fields.
Preserve the original amount for costs and persistence. The model projection alone uses float32.
The transformer validates the join flag, applies saved training encodings and derives relative
time from TransactionDT seconds. It accepts precomputed Vesta attributes for historical replay.
Missing numeric outputs are NaN internally and need conversion to null before JSON serialization.

Interactive documentation is served by the running service at
`http://127.0.0.1:8000/docs` (Swagger UI) and `/openapi.json`.

```mermaid
sequenceDiagram
    participant C as Client
    participant A as API (FastAPI)
    participant P as PostgreSQL
    C->>A: POST /v1/score (X-API-Key)
    A->>A: request id, size limit, load shedding, auth, rate limit, validation
    A->>P: transaction_id already stored?
    alt identical request already scored
        P-->>A: stored prediction
        A-->>C: 200 (idempotent_replay)
    else new
        A->>P: history primitives for dest / orig (earlier hours)
        A->>A: derive features -> model -> calibrator -> policy
        A->>P: BEGIN; insert transaction, prediction, outbox event; COMMIT
        A-->>C: 201 decision
    end
```

## Authentication

Header `X-API-Key: <key>`. Create a key:

```powershell
python -m riskstream.cli create-api-key --name demo --roles scorer,reader,labeler
```

The command prints the key once, and the JSON entry for `API_KEYS` in `.env`.

| role | endpoints |
|---|---|
| scorer | `POST /v1/score` |
| reader | `GET /v1/transactions/{id}`, `GET /v1/predictions`, `GET /v1/model` |
| labeler | `POST /v1/labels` |

## Endpoints

| method and path | auth | purpose |
|---|---|---|
| `GET /health/live` | none | process is running |
| `GET /health/ready` | none | model loaded and database reachable; 503 otherwise |
| `GET /metrics` | none | Prometheus metrics |
| `POST /v1/score` | scorer | score and store a transaction |
| `GET /v1/transactions/{transaction_id}` | reader | stored transaction (masked), prediction, label |
| `GET /v1/predictions?decision=REVIEW&limit=50&cursor=...` | reader | newest first, keyset pagination |
| `GET /v1/model` | reader | loaded model and policy |
| `POST /v1/labels` | labeler | attach the known outcome |

### `POST /v1/score`

```json
{
  "transaction_id": "txn_10001",
  "timestamp": "2026-01-25T10:30:00Z",
  "type": "TRANSFER",
  "amount": 4500.0,
  "orig_account_id": "C1231006815",
  "orig_balance_before": 4500.0,
  "dest_account_id": "C553264065",
  "dest_type": "CUSTOMER"
}
```

Response shape (values depend on the model and history):

```json
{
  "transaction_id": "txn_10001",
  "fraud_probability": 0.0,
  "risk_level": "LOW",
  "decision": "APPROVE",
  "model_version": "<model version>",
  "policy_version": "2.0.0",
  "feature_version": "1.0.0",
  "scored_at": "...",
  "idempotent_replay": false,
  "latency": {"feature_ms": 0.0, "inference_ms": 0.0, "total_ms": 0.0}
}
```

* `timestamp` must include a timezone. It maps to PaySim's hourly step:
  `step = floor((timestamp - 2026-01-01T00:00Z) / 1 h) + 1`.
* Mapping from PaySim columns: `nameOrig` -> `orig_account_id`,
  `oldbalanceOrg` -> `orig_balance_before`, `nameDest` -> `dest_account_id`,
  destination id prefix `M`/`C` -> `dest_type`. Post-transaction balances and
  destination balances are not accepted.
* Amounts and balances are rounded to 2 decimals before features are computed
  and stored.

| status | meaning |
|---|---|
| 201 | scored and stored |
| 200 | identical request already scored; stored result returned |
| 401 / 403 | missing or invalid key / key lacks the role |
| 409 | `transaction_id` exists with different content |
| 413 | body larger than 16 KB |
| 422 | validation failed (field locations listed, values not echoed) |
| 429 | rate limit; see `Retry-After` |
| 503 | model or database unavailable, or server at capacity. No decision was made |

### `POST /v1/labels`

```json
{"transaction_id": "txn_10001", "is_fraud": true, "source": "chargeback", "label_time": "2026-01-27T09:00:00Z"}
```

`source` is one of `chargeback`, `analyst_review`, `customer_report` or
`simulation`. The server records `available_at` (time of receipt) for
delayed-label analysis.

| status | meaning |
|---|---|
| 201 | recorded |
| 200 | identical label already recorded |
| 404 | unknown transaction |
| 409 | a different label exists; labels are never overwritten |
| 422 | `label_time` before the transaction or in the future |

## Errors

Every error uses the same envelope:

```json
{"error": {"code": "transaction_id_conflict", "message": "...", "request_id": "3f2c...", "details": null}}
```

Unexpected errors return `internal_error` with no internal detail. Quote the
`request_id` to find the full error in the logs.

## Headers

* `X-Request-ID`: echoed if supplied and safe (`[A-Za-z0-9._:-]{1,128}`), otherwise generated.
* `X-Correlation-ID`: echoed if supplied, otherwise equal to the request id.
* `Location` on scoring responses; `Retry-After` on 429 and 503.

## Metrics

| metric | type | labels |
|---|---|---|
| `riskstream_http_requests_total` | counter | method, route (template), status |
| `riskstream_http_request_duration_seconds` | histogram | method, route |
| `riskstream_score_stage_seconds` | histogram | stage: idempotency_check, history_query, feature_derivation, model_inference, persist |
| `riskstream_decisions_total` | counter | decision, model_version |
| `riskstream_fraud_probability` | histogram | model_version |
| `riskstream_http_inflight_requests`, `riskstream_load_shed_total` | gauge, counter | |
| `riskstream_rate_limited_total`, `riskstream_auth_failures_total` | counter | client / reason |
| `riskstream_idempotent_replays_total`, `riskstream_conflicts_total` | counter | endpoint |
| `riskstream_labels_total` | counter | source, is_fraud |
| `riskstream_dependency_errors_total` | counter | dependency |
| `riskstream_db_pool_checked_out`, `riskstream_db_pool_size` | gauge | |
| `riskstream_model_loaded`, `riskstream_model_info` | gauge | versions |

Design decisions: [ADR 0007](decisions/0007-inference-service-design.md).

## IEEE-CIS timeline

With a reader key, insert /timeline before the query string in the score response's
Location URL. For example, use
`GET /v1/ieee-cis/transactions/ieee_1/timeline?scenario_id=demo`.

- Use the opaque `trace_id` to match the scored event. Render `stages` in array order
  using `stage_id` within each attempt. Keep `retries` separate. An identical retry
  returns the original prediction. A concurrent losing request can also have timed computation.
- `event_time_s` is the historical dataset clock. Stage times are UTC. Durations in
  milliseconds measure local computation. Null means unavailable. A committed row proves
  persistence without providing the exact commit time.
- The worker sends optional X-IEEE-Delivery JSON with event_id, topic, partition, offset,
  received_at and optional generated_at_ms. These are scorer-reported observations.
  An offset indicates ingestion, not the time the producer received confirmation.
  Direct HTTP requests omit these stages. Older rows without a trace use origin `legacy`.
- Poll after scoring. Before commit, a missing payment returns 404. The final stage goes
  from `pending` or `retry_pending` to `completed` when the relay records acknowledgement.
  Missing outbox evidence gives `unknown`. Attempts count relay sends, not API retries.
  Failed requests and dead letters are outside this committed-payment view.
- REVIEW is a model policy decision. There is no investigation or fraud label implied.
  The endpoint returns a snapshot, so a UI can replay past steps and refresh relay state.

## IEEE-CIS scenario clock

Apply migration 0005 with `python -m riskstream.cli db-upgrade`. The API needs the
IEEE feature contract and local canonical val/test splits in data/processed/ieee_cis/splits.
Compose mounts the split directory read-only for the API. Keep labeler keys server-side.

After scoring a replay, use the same scenario, split, offset and payment count.
For example, after the first 512 validation payments in scenario demo, send
`POST /v1/ieee-cis/scenarios/demo/clock` with a labeler key and JSON body

```json
{"split":"val","offset":0,"count":512,"elapsed_s":0}
```

1. The API checks each ID and exact scoring input fingerprint against the historical
   split. A missing or modified payment returns 409 without changing the clock.
   A range beyond the split returns 422. Use 1 to 10,000 payments per scenario.
2. Time starts at the last payment in that range using epoch + (event_time_s - 86400)
   seconds. To pause, send nothing. Read the persisted snapshot using a reader key
   with GET at the same URL. Before initialization GET returns 404.
3. Repeat POST with elapsed_s set to 86400 for one day or 7776000 for 90 days.
   This is an absolute offset from the latest payment in the range, limited to 365 days.
   An identical request is safe to retry. To extend a replay increase cumulative count,
   keeping split and starting offset fixed. Time and count cannot decrease (409).
   Use a new scenario to restart. Only the specified range participates.
4. Refresh the transaction timeline. simulation_time is the scenario clock. An
   outcome_received stage appears only when label_time is at or before that clock.
   Its at value is wall-clock receipt time. The source is a simulated analyst review
   or chargeback, not a human action. The observed count includes both positive and
   negative labels. Declines and approved legitimate payments remain unobserved.
   No future label schedule is returned. The ordinary PaySim label API is unchanged.

Clock changes, observed outcomes and audit records commit together. This is a manually
advanced historical simulation. Scoring and broker delivery do not advance time.

## IEEE-CIS scenario monitoring

Run migration 0006. For a clock created before this migration, repeat its last successful
POST once to verify and save membership. Use a reader key for
`GET /v1/ieee-cis/scenarios/demo/monitoring`. Refresh after a clock advance or extension.

- A report covers only the clock's ordered payment IDs. A scored payment outside that
  range stays out, including a payment sharing the same timestamp. The endpoint reads
  PostgreSQL without loading historical truth, recomputing predictions or reading the model.
- Pass `?transaction_id=ieee_1` to open the entire cohort containing a transaction.
  Optional filters are `model_version`, `policy_version` and `role=champion` (default)
  or `role=canary` for a canary cohort. Mixed model, policy or feature versions require selection
  (409). Missing clock, payment or cohort returns 404.
- `labels` counts released observations, including early reviews. `overall.decisions`
  and review share include all payments. Review limits come from scoring time and are
  null if missing or inconsistent. A missing label is not a confirmed negative.
- `overall.observed` and `weeks` use the offline observed convention after 720 hours.
  Precision is known reviewed fraud divided by reviews. Recall is known reviewed fraud
  divided by known reviewed plus approved fraud. Declines have unknown outcomes.
  Expected cost uses configured approved fraud loss, review leakage and review expense.
  False decline cost is unknown. Overall metrics need one mature payment, weekly metrics
  need 200. Zero denominators give null. Calibration uses known fraud among mature
  non-declines. Selective labels can bias these estimates.
- For drift, replay at least 1,000 payments of a single version. Compare the first 500
  and latest 500 in canonical order. PSI and KS measure changes in feature and score
  distributions. The report includes decision mix and up to 15 leading features.
  Below 1,000, drift is unevaluated. A drifted feature or score sets
  `retraining.investigate_drift` as a review prompt only. Training remains offline.
- For a demo, replay 1,024 validation payments, set count to 1024 with elapsed_s 0,
  then repeat with elapsed_s 7776000. Compare labels and matured performance.
  Advancing time alone should leave the decision mix and input drift unchanged.

## Rollout observations

Both score endpoints return the served role (champion or canary) including on retries.
Use a reader key for `GET /v1/rollouts/paysim` or `GET /v1/rollouts/ieee_cis`.
An optional positive generation parameter selects a previous rollout. Unknown or
cross-dataset generations return 404. The candidate_loaded flag refers to the current
API process. The mode and generation refer to persisted release state. The
[operator runbook](phase_8.md) describes the paired statistics, limitations and CLI.

## Console sessions and events

Open `/console` for the live IEEE replay controls. The browser uses pairing and a
scoped HttpOnly cookie for `/v1/console` endpoints. See the [console contract](phase_8_5_2.md#browser-api)
for controls, replay limits, event cursors and recovery.
