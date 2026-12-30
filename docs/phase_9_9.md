# Phase 9.9 · Infrastructure failure injection and recovery

## What changed

The [first worker probe](../reports/phase_9/9_9_recovery/20261230T053611Z-8089c04fe4/recovery.json) took 30.140 seconds to recover against the unchanged 30-second objective. The old 30,000 ms Kafka consumer session timeout left virtually no time for reassignment or replay after an abrupt exit. The shared [streaming configuration](../configs/streaming.yaml) now uses **20,000 ms**. This affects every consumer using that configuration, including feature updates. A stalled consumer can be reassigned sooner during a long scheduling pause. The five-minute maximum poll interval is unchanged. Restart existing consumers to load the setting.

The [first retest](../reports/phase_9/9_9_recovery/20261230T054036Z-f377673731/recovery.json) drained eight pending inputs in **20.653 seconds**. The retest includes launching a fresh Python worker process. The original probe used a replacement consumer inside the controller. Both measure from starting the replacement to completing consumption and closing the consumer, then independently check committed lag. The retest measured 20.711 seconds from the controller observing the crash to confirming zero lag. These are individual measurements on a local broker with a small backlog.

A [repeat with the same settings](../reports/phase_9/9_9_recovery/20261230T054204Z-37edb3ca6e/recovery.json) drained in 20.605 seconds and confirmed zero lag at 20.678 seconds. The same 13 IDs reconciled within that run.

## Faults and observed behaviour

The process tests use 13 synthetic PaySim-format transfers at step 700. Each has two new accounts and an independent ID. The private database has no prior payment history. The isolated Redis fixture supplies fresh heartbeat metadata for this empty history. This checks dependency selection and recovery, without claiming a full historical cache rebuild.

| Injection | Evidence from the first retest | Recovery check |
|---|---|---|
| Pause the private Redis container | Readiness degraded. A transfer scored via PostgreSQL in 136 ms | Unpause, refresh test heartbeat metadata, verify the next payment uses Redis |
| Add 25 ms per PostgreSQL response read | Scoring succeeded in 224.8 ms | Remove the delay before testing disconnection |
| Block PostgreSQL traffic from the disposable API | Liveness 200, readiness 503, scoring 503 with a retry header | No partial transaction, prediction or outbox row. Restore access and retry the same ID for 201 |
| Simulate disk exhaustion | A trigger raises PostgreSQL SQLSTATE 53100 at outbox insertion. Scoring returns 503 | The entire write rolled back. Removing the trigger allowed a clean retry. The physical disk was never filled |
| Stop the API during a database read | The interrupted caller saw a transport error. No partial writes. API startup took 11.91 s | Same console session, scenario, revision, counters and cursor. Retrying creation returned the same scenario. A previously committed payment returned 200 and the interrupted payment returned 201 |
| Exit worker after score commit and before offset storage | Eight records waiting, including an explicit redelivery and a poison message | Five new decisions, two duplicate responses, one dead letter and zero remaining lag |
| Invalid JSON followed by valid records on the same partition | The dead-letter record contained the original bytes and source topic | Later payments completed without manually advancing offsets |
| Deny a new relay access to its local Redpanda bootstrap endpoint | All 13 publication attempts failed, with all 13 rows still pending | Restore the endpoint and start a fresh relay. Shared broker stayed online |
| Exit relay after Kafka delivery and before SQL commit | All 13 deliveries reached the broker while all 13 outbox rows remained pending | The new relay republished all 13. Redis applied 13 and ignored 13 duplicates. Transaction and event ID pairs matched exactly, and downstream lag returned to zero |

The database check compares exact IDs across transactions, predictions and published outbox rows. Kafka delivers at least once. The duplicate protection comes from durable payment identity at scoring and stable event IDs at feature application. No new IDs were generated for retries.

## Console, model and capacity checks

- [Edge walkthrough](../reports/phase_9/9_9_recovery/riskstream_validation_62346e037f4c4f6286acc5aa5afe1c87/browser.json) used 1,024 scored IEEE-CIS payments. The test cut a real server-sent event response after 40 checkpoints. The browser resumed at cursor 4,075, loaded the remaining 60 in 1,354 ms and ended at 4,135 with 100 consecutive entries. Another owner received 404 for protected resources. A viewer could not move the clock. The mature scenario was also reopened from PostgreSQL.
- The release tests exercise injected candidate faults, shadow isolation, automatic rollback and baseline serving. The [release rehearsal](../reports/phase_9/9_9_recovery/riskstream_validation_62346e037f4c4f6286acc5aa5afe1c87/rehearsal.json) records a real IEEE-CIS canary and rollback with stable retry routing.
- The API suite checks controlled overload rejection. For measured simultaneous audiences and excess traffic see [9.7 console concurrency](phase_9_7.md) and [9.8 stress](phase_9_8.md). Phase 9.8's full-duration measurement remains outstanding.

## Operational checks and limitations

The retest scraped three database dependency errors and two Redis errors. These are counters, not distinct incidents. [Alert rules](../infrastructure/prometheus/alerts.yml) and [runbooks](incident_runbooks.md) use sustained windows for many faults. The short, isolated tests did not take shared exporters offline. Promtool tests evaluate synthetic time series separately. No live alert notification or physical host failure was tested.

For an incident, check readiness and the selected feature source before retrying. Restore database access before replaying a failed payment with its original ID. For a worker crash, watch committed lag while restarting the same group. For an unavailable broker, preserve pending outbox rows, restore connectivity and restart the relay. Verify lag and exact event identities before declaring recovery. Inspect the dead letter and correct the source payload before replay.

## Verification on 30 December 2026

| Command scope | Result |
|---|---|
| Isolated recovery suite including Edge | 46 passed, no skips |
| Unit, API and streaming suites including Promtool | 424 passed |
| Storage, model and feature-parity suites | 97 passed, one warning. Prefect reported a logging error while stopping its temporary server after pytest completed with exit code zero |

The integration command repeats some API and streaming tests. The row counts overlap. Both recovery runs exited successfully after the timeout change. The original shared containers were healthy after testing, with no remaining test databases, private cache containers or recovery topics.

## Reproduction

With the project environment, model bundles, IEEE-CIS validation data, Docker, Edge and Playwright available, leave local port 8100 free. Run sequentially.

~~~powershell
docker compose up -d postgres redis redpanda
venv/Scripts/python.exe -m loadtest.recovery
venv/Scripts/python.exe -m scripts.validate_lifecycle --recovery
venv/Scripts/python.exe -m pytest tests/unit tests/api tests/streaming -q
venv/Scripts/python.exe -m pytest tests/storage tests/model tests/feature_parity -q
~~~

The harness creates a disposable database, loopback Redis container, private topic set and consumer groups. It uses a loopback forwarding socket for database faults and another for broker bootstrap interruption. Only the outage producer uses a shortened delivery timeout. The replay worker and successful relay use project settings. A worker objective miss returns nonzero even when the integrity checks finish. The separate integration suite requires browser evidence and rejects skipped tests. Keep logs and credentials out of version control.
