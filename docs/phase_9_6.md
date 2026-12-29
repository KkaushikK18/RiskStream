# Phase 9.6 | Streaming throughput and consumer lag

## Scope

Use one host API, one synchronous scoring worker and a separate relay and sink.
The worker, relay and sink run in threads in the driver process. The broker is
local Redpanda. PostgreSQL is disposable. Each run creates four uniquely named
topics and two consumer groups. Producers only publish into run-specific topics.
The relay adapter checks the expected logical outbox destination before routing
to the isolated scored topic. The PaySim sink uses a fresh Redis key namespace
in database 14 for incremental updates. It starts with an empty history and
does not provide the API's historical features. IEEE-CIS reads validation rows,
uses a unique scenario and validates scored events without a Redis write.

## Run

Start only PostgreSQL, Redis and Redpanda. Use the project virtual environment.
Run one command at a time on port 8100. Keep the host safety limits in
[load.yaml](../configs/load.yaml) in effect.

```powershell
docker compose up -d postgres redis redpanda
python -m loadtest.stream ieee --rate 5 --seconds 60
python -m loadtest.stream paysim --rate 5 --seconds 60
python -m loadtest.stream ieee --rate 10 --seconds 60 --hold 10
```

The hold delays worker startup while ingestion continues. Check the observed
backlog and remaining delivery time. The driver permits up to 25 events/s,
600 seconds of input and a bounded drain period. The default drain budget is
60 seconds. A safety trip stops new inputs and invalidates the result.
A short successful run verifies delivery at the specified load. Sustainable
capacity needs longer, repeated measurements with stable lag.

## Read the evidence

- The producer schedules one event per interval. Broker callback latency
  includes local polling delay. Worker HTTP time includes message parsing,
  request serialization, API processing and response handling.
- End-to-end time starts at the send call and ends after schema validation
  or Redis application. One monotonic clock covers the driver and its threads.
  The API can return after the relay has already observed a database commit.
- Samples contain per-partition lag from committed offsets and high watermarks.
  Auto-commit delay can temporarily inflate lag. Final lag is checked again
  after consumer close. Pending count and oldest age come from PostgreSQL.
- Throughput divides deliveries by the greater of input duration and elapsed
  time to the final delivery. Drain measures the tail after scheduled input.
  Results include cold starts. They are separate from Phase 9.5 API percentiles.
- Reconciliation checks exact transaction IDs across producer callbacks,
  HTTP creations, stored decisions, outbox rows, published rows and downstream
  records. It also checks transaction/event ID pairs, consumer outcomes and
  zero final lag. Raw payloads remain under ignored logs. Reports contain
  aggregate metrics only. Tests reject equal counts with different identities.


## Initial evidence

See the [measured runs](../reports/phase_9/9_6_streaming/summary.md).
Rebuild the table with `python -m loadtest.stream_summary`. The earliest
successful IEEE-CIS run predates the in-window counter. A dash means that
field was unavailable. Per-stage API timings were added after the initial
5/s runs. PaySim uses histogram estimates and IEEE-CIS uses stored traces.

At 5 events/s over 60 seconds, both paths delivered 300 of 300 with exact
ID matches and no pending rows or lag at shutdown. The 95th percentiles for
worker HTTP and end-to-end delivery were 48.93 and 258.20 ms for IEEE-CIS,
55.85 and 273.52 ms for PaySim. Compare API targets only with matching
request measurements. Broker delivery includes relay polling and processing.

In the 10/s IEEE-CIS worker-delay experiment, scoring lag peaked at 107
events at 10.69 seconds. It first returned to zero after the peak at 19.16
seconds, while arrivals continued. 598 of 600 reached the sink within the
scheduled minute. The last arrived 53 ms later. This exercises backlog
recovery under continuing arrivals. Crash and restart testing belongs to 9.9.

### Exclusions and limits

Two development trials were excluded before ID validation was accepted.
The first used timestamps as Counter weights and tripped the paging guard.
The next stalled in the publisher and required manual cleanup. The driver now
counts keys and bounds poll time at zero. Neither trial contributes a latency
or reliability claim.

The first PaySim 25/s attempt hit 5,893 hard page-ins/s over ten samples.
At the final sample, 645 had been sent and 622 consumed. The guard interrupted
processing with work outstanding. This is a resource stop. Proving recovery
after an abrupt interruption requires retaining and replaying the same state.


## 25 events/s comparison

Over one minute IEEE-CIS delivered 1,498 in the input window and the final
two within 195 ms. PaySim delivered 1,489 in the input window and the final
eleven within 336 ms on repeat. End-to-end p95 was 394.04 ms and 576.83 ms
respectively. Peak sampled scoring lag was 27 and 30. All 1,500 IDs matched
in each completed experiment. These runs establish short-window throughput.
They do not locate a saturation threshold. The PaySim stop above means the
same offered rate was sensitive to host conditions.

Five completed experiments covered 4,200 deliveries across independent
scenarios. Every final lag and pending count was zero. The stopped experiment
is excluded from those totals. After testing there were no remaining load
databases, rs96 topics, broker groups or rs96 Redis keys. The targeted unit
and streaming suites passed 90 tests. Future capacity work should repeat
longer windows with warm-up, especially before using 25/s as a sustained SLO.

Run the same comparison with these commands after the service startup above.

```powershell
python -m loadtest.stream ieee --rate 25 --seconds 60 --drain 90
python -m loadtest.stream paysim --rate 25 --seconds 60 --drain 90
python -m loadtest.stream_summary
```
