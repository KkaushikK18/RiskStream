# Phase 9.10 · Model serving and rollout overhead

## Experiment

Each run starts a fresh Uvicorn API on a loopback socket with its own PostgreSQL database, test keys and a single sequential HTTP client. The IEEE-CIS validation split supplies the first 100 payments in canonical order. Ten warm-up writes precede each run. For each measured stage we resubmit those 100 payments under a fresh scenario ID so the API scores them again. The client verifies payment identity, route, champion outputs and HTTP status. Before cleanup it checks stored roles, decisions, probabilities, policy versions and the exact outbox keys.

- **Plain** loads only the IEEE-CIS baseline and times a separate TreeSHAP pass between two scoring windows.
- **Challenger** loads the baseline and the local retrained challenger. The first window serves the baseline with the candidate loaded. Shadow runs candidate inference in a background thread. Only the baseline response goes to the client. The harness waits for pending shadow writes, checks all 100 audit pairs and tests the approval gate before restoring baseline.
- **Routing** uses the baseline bundle and a temporary, test-only policy version with unchanged thresholds. The harness exercises real release transitions at 1%, 5%, 25% and 100%, then raises an error in candidate scoring. It checks automatic rollback, a retry of an already served canary payment and a final champion window. No registry alias, deployed policy, or promotion record is changed.

The baseline is `20261124083727-ieee_cis-lightgbm_no_behavior`. The shadow challenger is `20261209070706-ieee_cis-retrain-lightgbm_no_behavior`. PaySim is intentionally unconfigured in this process. Its startup warning is expected. The measurements apply to the IEEE-CIS scoring endpoint only.

### Interpretation

HTTP latency includes API processing and the database transaction. The inference field includes the rollout lookup and synchronous candidate path. Background shadow work can finish after HTTP response delivery. CPU time covers the benchmark client, API and background work in one process. PostgreSQL runs separately. Private memory is sampled at stage end and includes both the harness and the serving process.

Percentiles use nearest ranks. The paired median is computed from the 100 per-payment differences relative to the first window of the same run. Fixed order, small samples, process warm-up and host activity can move the tail. These windows measure single-client latency, not concurrent capacity or a production SLO guarantee.

## Real challenger

| Run | Baseline p95 | Shadow p95 | Restored p95 | Paired median change | CPU ms/request, baseline → shadow |
|---|---:|---:|---:|---:|---:|
| [1](../reports/phase_9/9_10_rollout/20261230T110334Z-21a977c6d9/summary.json) | 43.70 ms | 50.73 ms | 58.71 ms | +5.16 ms | 18.28 → 25.78 |
| [2](../reports/phase_9/9_10_rollout/20261230T110707Z-b22c782db0/summary.json) | 48.62 ms | 45.43 ms | 54.73 ms | +1.46 ms | 20.78 → 21.41 |

In both runs the candidate disagreed with the baseline on two of 100 decisions. No candidate decision was served. Disagreement alone says nothing about which decision was correct. Candidate scoring p95 was 4.58 and 3.88 ms. The paired median increased in both runs while the p95 difference changed sign. There is no reliable fixed p95 penalty from these samples. Both attempts to enter the 1% stage stopped at the named approval requirement. The actual challenger remains ineligible for live traffic.

## Canary routing

The routing key is derived from scenario and payment ID. In each measured 100-payment window the four stages served 1, 5, 18 and 100 candidate decisions. The configured percentage is a routing probability. At 25% it does not require exactly 25 customers in every group of 100.

The release guard requires 100 healthy paired outcomes before advancing. For the first three canary stages the controller supplied 99, 95 and 82 additional requests using separate scenarios selected for the candidate route. These are real writes and audit samples, excluded from the latency windows. The profile uses these requests to exercise the transition logic quickly. It is unsuitable for estimating the time or volume needed to qualify a rollout under natural traffic.


| Stage | [Run 1](../reports/phase_9/9_10_rollout/20261230T110412Z-19b4e738d7/summary.json) p95 ms | [Run 2](../reports/phase_9/9_10_rollout/20261230T110733Z-a12fc6891b/summary.json) p95 ms | Paired median change ms, runs 1 / 2 |
|---|---:|---:|---:|
| Baseline | 51.26 | 50.55 | — |
| Policy shadow | 54.91 | 58.95 | +3.88 / +5.14 |
| 1% | 58.85 | 49.96 | +2.73 / +0.32 |
| 5% | 50.77 | 45.56 | +0.29 / −0.18 |
| 25% | 79.88 | 46.38 | +3.64 / +0.30 |
| 100% | 65.83 | 59.63 | +9.33 / +11.62 |
| Restored | 43.88 | 38.85 | −3.03 / −0.32 |

The 100% stage runs baseline inference and then synchronous candidate inference for every request, including guard checks and paired audit writes. Inference p95 rose from 12.22 to 27.83 ms and from 11.54 to 24.20 ms. CPU time per request went from 20.00 to 25.78 ms and 18.59 to 25.47 ms. Private memory grew by about 8 and 7 MiB from initial baseline to restored baseline. These small samples cannot establish a leak or predict the cost of a different model.

During the injected failure the same HTTP request returned a champion decision in 65.89 and 52.45 ms respectively. These are complete request times including fallback. The persisted mode returned to baseline with reason `candidate_error`. Retrying the earlier canary payment returned HTTP 200 with its original role, probability, decision and policy. No duplicate outbox record appeared.

## Plain serving and on-demand explanations

In the [plain run](../reports/phase_9/9_10_rollout/20261230T110828Z-0f8e01aa96/summary.json), scoring p95 was 45.17 ms before attribution and 51.95 ms after. The first TreeSHAP computation took 3,262 ms. The subsequent 99 had median 388 ms and p95 529 ms. All 100 explanations verified the model and feature fingerprints and reproduced the stored calibrated score within the explainer's tolerance. Timing covers explanation computation after fetching the data. It excludes HTTP, PostgreSQL reads and UI rendering. Keep this work on demand and outside synchronous authorization.

The process had about 774 MiB of private memory at the plain baseline and 794–797 MiB at the baselines with a candidate loaded. This suggests budgeting extra memory for simultaneous artifacts. It is a cross-process observation with allocator and host variability. Peak private memory during the plain profile reached 837 MiB with the independent explanation booster.

## Verification and limits

Across the five accepted runs, all 22 measured windows met the provisional IEEE-CIS p95 and p99 latency targets of 250 and 500 ms. All 2,804 successful creations reconciled with stored decisions and outbox records (two × 310, two × 987 and one × 210). The two idempotent retries are excluded. These are repeated validation payments in different scenarios. Two exploratory runs that overlapped were excluded. A loopback port reservation now prevents simultaneous benchmark instances. The normal memory and paging stops remain active.

The targeted regression suite passed 83 tests across routing, latency summaries, monitoring, recovery, release governance, IEEE-CIS scoring and explanation. Ruff checks passed.

### Reproduction

Run from the repository root with the local IEEE-CIS artifacts, validation split, model policies, Docker, configured database roles and project virtual environment. Leave port 8100 available. The server uses an ephemeral loopback port. Run profiles sequentially.

~~~powershell
docker compose up -d postgres
venv/Scripts/python.exe -m loadtest.rollout challenger
venv/Scripts/python.exe -m loadtest.rollout routing
venv/Scripts/python.exe -m loadtest.rollout plain
~~~

The benchmark writes summary JSON under reports/phase_9/9_10_rollout. Review the complete flag, stop reason, stage latency checks and reconciliation count before comparing runs. Temporary fixture policies stay under ignored logs. No operator approval is issued for the real challenger.
