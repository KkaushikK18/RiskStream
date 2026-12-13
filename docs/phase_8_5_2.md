# Phase 8.5.2 · Live replay controls

## Start on this laptop

The browser page is served by FastAPI at [http://127.0.0.1:8000/console](http://127.0.0.1:8000/console).
Use the project root and the existing .env for local credentials. PostgreSQL, Redis,
Redpanda, the canonical IEEE splits and the matching Phase 7.5 model must be available.
On a fresh installation prepare the services first.

```powershell
docker compose up -d postgres redis redpanda
venv\Scripts\python.exe -m riskstream.cli db-upgrade
venv\Scripts\python.exe -m riskstream.cli topics-create
venv\Scripts\python.exe -m scripts.run_console --check
```

With this workspace prepared, run the following command in a terminal.

```powershell
venv\Scripts\python.exe -m scripts.run_console
```

It starts the loopback API, IEEE scoring worker, shared outbox relay and replay producer.
Keep the terminal open. Use the printed pairing code once within two minutes.
Do not run a second stack on the same port. Ctrl+C stops the launcher and its children.
The services process existing pending work as well as new scenarios. Replay state remains
in PostgreSQL. To pair again, run this in another terminal.

```powershell
venv\Scripts\python.exe -m riskstream.cli console-pair --owner demo
venv\Scripts\python.exe -m riskstream.cli console-pair --owner demo --viewer
```

Each invocation returns a different code. Viewer codes allow reading that workspace only.
The owner identifies the local workspace. Anyone with the operator database credentials
can issue codes. This local pairing model is intended for the capstone laptop.
Use loopback HTTP or same-origin HTTPS. Session cookies are HttpOnly and SameSite Strict,
with Secure on HTTPS and a one-hour lifetime. Writes require matching Origin and the
session's CSRF token. Database records contain hashes of pairing and session secrets.
No permanent service key belongs in the browser.

## Demonstrate recovery

1. Start 32 validation payments at 5 per second. Pause after the first few. The
   producer stops scheduling new batches. Already sent payments can finish.
2. Refresh the browser, select the same scenario and resume. Published counts refer to
   ingestion acknowledgements. Committed counts refer to stored decisions. Relayed
   counts refer to acknowledged scored events. The last 100 checkpoints are displayed.
3. Completion requires all expected scored events to be acknowledged. For a queued job,
   check the producer. For a draining job, check the IEEE worker, relay and dead-letter
   topic. Keep failed producer jobs paused until the source or broker is repaired,
   then resume. A failed relay is retried by the existing relay service.
4. For the [capstone example](phase_8_5_1.md), choose validation, offset 0, count 1024.
   Keep the generated scenario ID. Outcome release is still controlled by the
   [existing restricted clock endpoint](api.md#ieee-cis-scenario-clock).
   The browser control page does not advance time, change policies or deploy models.

## Browser API

Relative to `/v1/console`. POST session takes a JSON object with a code. GET session
restores identity and CSRF token after reload. DELETE session revokes the cookie.
For scenario changes send X-CSRF-Token plus an Idempotency-Key of 8–100 letters,
digits, dots, underscores or hyphens. Reuse the same key and input on transport retry.
Reusing a key for different input returns 409.

| Method | Path | Contract |
|---|---|---|
| POST | /scenarios | 202. IEEE only, split val or test, offset ≥ 0, count 1–10,000, integer target rate 1–50. |
| GET | /scenarios | Most recently updated jobs in the paired workspace. Default 25, maximum 100. |
| GET | /scenarios/{id} | Current counters, status, control revision, last update, error and journal cursor. |
| POST | /scenarios/{id}/pause | Body includes the expected revision. Allowed from queued or running. |
| POST | /scenarios/{id}/resume | Same revision check. Allowed from paused or failed. |
| GET | /scenarios/{id}/events | Server-sent events. Last-Event-ID takes priority over after. Use once=true for one bounded page. |

The checkpoint event ID on the wire is the per-scenario cursor. The JSON event_id
is stable across reconnects. Every payment checkpoint also carries its trace ID.
Worker attempts use the ingestion event ID. A higher-than-current cursor returns
409, a missing history range returns 410. Reload a snapshot on a reset. Heartbeats
keep idle connections open. A stream does not hold a database connection while waiting.
A browser reload displays the most recent window, while reconnects request missing events.

## Consistency and limits

- Migration 0008 creates jobs, immutable input fingerprints, journal rows and session
  records. Job writers serialize cursor allocation using a PostgreSQL row lock.
  Decisions, duplicate records, relay updates and released outcomes are journaled
  alongside the corresponding database write. No future outcomes are sent.
- The runner claims work for 90 seconds, batches up to roughly a quarter second of
  target traffic, and releases database locks before broker IO. A failed or expired
  claim may resend a batch. Existing scoring idempotency protects decisions.
  Rate is a pacing target. Small bursts and late acknowledgements are possible.
- A broker acknowledgement may reach the journal after a fast consumer has committed.
  Read event kinds and attempt IDs rather than assuming causal order from timestamps.
  Fine-grained inference stages remain recorded in the committed timeline.
- The journal is retained locally without automatic deletion. The stream polls at
  500 ms while caught up. Phase 9 should measure retention, concurrent subscriptions
  and impact on scoring. The next command centre phase adds richer diagnostics.
  The shared DLQ is inspected separately. PaySim continues on its existing path.

## Repeat validation

```powershell
venv\Scripts\python.exe -m scripts.validate_lifecycle --console
```

This uses a unique disposable database and isolated topics. It checks browser access,
stale revisions, retries, expired claims, SSE recovery, receipt of a duplicate,
32 injected relay failures and 32 successful publications. JUnit results go under
`reports/phase_8_5_2/`. The separate Chrome smoke check used the control page with
a temporary local API and a fake producer. The real Redpanda check used HTTP and SSE.
