# Phase 9.8 · PaySim stress, spike and recovery

## Experiment

The earlier progressive test met its criteria at 25 requests/s and missed the latency target at 50. This test jumps directly from 5 to 100 requests/s and then back to 5. The same API process, database and clients run throughout. No restart, automatic retry or queue purge separates the windows.

| Profile | Warm-up | Baseline | Spike | Recovery | Scheduled payments |
|---|---:|---:|---:|---:|---:|
| Default | 120 s | 300 s | 600 s | 600 s | 65,100 |
| Diagnostic | 30 s | 30 s | 60 s | 120 s | 6,900 |
| Trial | 10 s | 15 s | 30 s | 30 s | 3,275 |

Use the project virtual environment, configured local PaySim data and serving artifacts, PostgreSQL and Redis. The API binds to loopback port 8100. Redpanda is unnecessary because the relay is off. Outbox rows remain in the disposable database until reconciliation and cleanup.

~~~powershell
docker compose up -d postgres redis
venv/Scripts/python.exe -m loadtest.spike --diagnostic
venv/Scripts/python.exe -m loadtest.spike
~~~

Each command prepares its own database and writes a timestamped summary under [9_8_spike](../reports/phase_9/9_8_spike/). Use --trial for a short tooling check. Per-payment logs, inputs and ephemeral configuration stay under ignored logs/loadtest. Run one profile at a time. The controller uses the existing start threshold, page-in guard, available-memory and swap limits in configs/load.yaml.

### How to interpret the results

- Locust HTTP sessions share a fixed-rate scheduler with 128 slots and a 10 s request timeout. The scheduler uses an absolute monotonic clock, fresh test-period payments and no retries. It records local misses separately when no slot is free or dispatch falls at least one second behind. The isolated scorer key uses the ladder's 10,000 requests/s quota. The API's in-flight limit stays in place.
- Assign outcomes by scheduled time, including requests finishing after the load drops. Throughput counts successful scheduled requests per second. The separate completions count uses response time boundaries. Drain time ends at the last observed spike response. Sampled server counter deltas can miss boundary events. Use the client log for exact response counts.
- Latency percentiles use successful HTTP 201 responses and nearest ranks. Rejection latency is separate. Compare success against 99%, successful throughput against 95% of target, p95 against 100 ms and p99 against 500 ms. Recovery requires the whole window and every full recovery minute to pass. The completion flag describes execution, independent of overload, integrity and recovery outcomes.
- Match the actual acknowledged ID set with both persisted tables. Check duplicates, missing IDs, additional commits and differences between predictions and outbox events. A transport error alone cannot establish whether the transaction committed. A safety stop can leave in-flight work unlogged. Never infer sustained capacity from a partial window.

## Diagnostic results on 30 December 2026

| Window | HTTP 201 | HTTP 503 | Connection errors | Successful/s | p50 ms | p95 ms | p99 ms |
|---|---:|---:|---:|---:|---:|---:|---:|
| Warm-up | 150 | 0 | 0 | 5 | 38.6 | 47.4 | 74.6 |
| Baseline | 150 | 0 | 0 | 5 | 39.1 | 46.1 | 58.1 |
| Spike | 3,143 | 2,856 | 1 | 52.38 | 1,224.4 | 1,495.8 | 1,696.5 |
| Recovery | 599 | 1 | 0 | 4.99 | 39.7 | 53.0 | 90.6 |

All scheduled requests were sent. During overload the sampled API reached 64 concurrent requests, with five checked-out database connections at peak. The load-shedding counter increased and no increase was observed in per-key rate limits. Rejections had a p95 of 196 ms. The final spike response arrived 858 ms into recovery. Both recovery minutes passed, with p95 of 54.1 and 50.2 ms. All 4,042 acknowledgements had exactly one prediction and one outbox record. No rejected or unconfirmed requests appeared in either table.

### Interrupted runs

The initial trial stopped during recovery after sustained paging at 1,815 pages/s. All 1,641 acknowledged IDs were present. Each table had one extra row. That trial did not classify the extra ID, so the cause remains unresolved. Subsequent measurements classify extra IDs by client status. Two default attempts stopped during warm-up and baseline respectively, at 5,676 pages/s over 10 seconds and 1,093 pages/s over 60 seconds. All 227 and 1,317 respective acknowledgements reconciled. After the first default attempt the project broker was stopped and Docker statistics polling reduced to once per 60 sampler iterations. Host safety thresholds were unchanged.

A third default attempt stopped in warm-up at 5,946 pages/s over 10 seconds. All 281 acknowledgements matched. No full attempt reached the spike. The ten-minute overload and recovery windows remain unverified. Rerun the default on a quieter host with sufficient RAM and record the environment before comparing results.

[Diagnostic summary](../reports/phase_9/9_8_spike/20261230T052040Z-636fc110bb/summary.json) · [Trial](../reports/phase_9/9_8_spike/20261230T051032Z-ee944204de/summary.json) · [Attempt 1](../reports/phase_9/9_8_spike/20261230T051248Z-e06cdec9f7/summary.json) · [Attempt 2](../reports/phase_9/9_8_spike/20261230T051502Z-9b961076aa/summary.json) · [Attempt 3](../reports/phase_9/9_8_spike/20261230T052542Z-f69325a6df/summary.json)

The diagnostic recovery rejection was the first request after the rate dropped. The next request succeeded in 656 ms. For a live presentation keep normal traffic within the earlier measured 25 requests/s envelope. A caller receiving a connection error should check the original payment ID before retrying. The benchmark deliberately omits retries to isolate overload behaviour.
