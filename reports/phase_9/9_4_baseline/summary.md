# 9_4_baseline summary

## PaySim (`POST /v1/score`)

| Run | OK / requests | Throughput | Client p50 / p95 / p99 | Server p50 / p95 / p99 | p95 per minute | Free RAM start / min | Lost / dup |
|---|---|---:|---|---|---|---|---|
| [baseline-r1](20261215T142913Z-paysim-baseline-r1/report.md) | 1,428 / 1,428 | 4.78 req/s | 38 / 87 / 210 ms | 38.61 / 87.08 / 215.63 ms | 96.72, 73.663, 76.25, 78.818, 145.212 | 895 / 392 MB | 0 / 0 |
| [baseline-r2](20261215T145021Z-paysim-baseline-r2/report.md) | 1,469 / 1,469 | 4.92 req/s | 38 / 99 / 190 ms | 36.18 / 97.22 / 201.29 ms | 137.782, 62.767, 80.093, 89.698, 80.489 | 795 / 478 MB | 0 / 0 |
| [baseline-r3](20261215T150221Z-paysim-baseline-r3/report.md) | 1,506 / 1,506 | 5.04 req/s | 39 / 65 / 160 ms | 40.72 / 65.83 / 177.71 ms | 164.881, 52.795, 59.911, 55.741, 55.079 | 820 / 304 MB | 0 / 0 |

Pooled over 4,403 successful requests: p50 **38.453 ms**, p95 **78.818 ms**, p99 **194.449 ms**, max 1242.68 ms. Run-to-run p95 ranged 65–99 ms.

Provisional targets: p95 ≤ 100 ms **met** pooled (met in every run); p99 ≤ 500 ms **met**; success ≥ 99% **met**; correctness **passed**.

Server time by stage (median of the runs' values):

| Stage | p50 | p95 | p99 |
|---|---:|---:|---:|
| idempotency_check | 6.22 ms | 16.93 ms | 52.54 ms |
| history_query | 11.27 ms | 24.76 ms | 56.52 ms |
| feature_derivation | 3.35 ms | 7.74 ms | 14.38 ms |
| model_inference | 1.66 ms | 3.71 ms | 6.14 ms |
| persist | 12.57 ms | 29.34 ms | 71.79 ms |

## IEEE-CIS (`POST /v1/ieee-cis/score`)

| Run | OK / requests | Throughput | Client p50 / p95 / p99 | Server p50 / p95 / p99 | p95 per minute | Free RAM start / min | Lost / dup |
|---|---|---:|---|---|---|---|---|
| [baseline-r1](20261215T144442Z-ieee-baseline-r1/report.md) | 1,470 / 1,470 | 4.93 req/s | 34 / 92 / 170 ms | 30.23 / 82.08 / 173.89 ms | 102.557, 59.287, 101.385, 61.198, 91.867 | 943 / 679 MB | 0 / 0 |
| [baseline-r2](20261215T145643Z-ieee-baseline-r2/report.md) | 1,490 / 1,490 | 4.99 req/s | 34 / 86 / 150 ms | 30.19 / 80.6 / 157.86 ms | 112.201, 72.27, 78.412, 71.165, 71.074 | 662 / 338 MB | 0 / 0 |
| [baseline-r3](20261215T150839Z-ieee-baseline-r3/report.md) | 1,525 / 1,525 | 5.11 req/s | 35 / 48 / 67 ms | 29.92 / 48.73 / 71.63 ms | 57.385, 44.348, 44.685, 47.804, 47.337 | 998 / 780 MB | 0 / 0 |

Pooled over 4,485 successful requests: p50 **34.694 ms**, p95 **68.373 ms**, p99 **147.728 ms**, max 290.077 ms. Run-to-run p95 ranged 48–92 ms.

Provisional targets: p95 ≤ 250 ms **met** pooled (met in every run); p99 ≤ 500 ms **met**; success ≥ 99% **met**; correctness **passed**.

Server time by stage (median of the runs' values):

| Stage | p50 | p95 | p99 |
|---|---:|---:|---:|
| features_prepared | 0.36 ms | 0.64 ms | 0.88 ms |
| policy_applied | 0.05 ms | 0.09 ms | 0.13 ms |
| prediction_generated | 2.81 ms | 5.07 ms | 6.50 ms |
