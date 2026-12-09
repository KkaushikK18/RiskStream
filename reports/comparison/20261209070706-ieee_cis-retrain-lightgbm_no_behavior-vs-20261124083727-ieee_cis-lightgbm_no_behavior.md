# Champion vs challenger: REJECTED

Champion `20261124083727-ieee_cis-lightgbm_no_behavior` (policy ieee-1.1.0). Challenger `20261209070706-ieee_cis-retrain-lightgbm_no_behavior` (policy ieee-1.1.0). Rule `4a12b52ee8297efc`.

Window: days 152-181 (30 days, 85,429 payments, 2,994 fraud), simulated clock day 212. Both models are later than their own tuning windows' end.

| | champion | challenger |
|---|---:|---:|
| PR-AUC | 0.5534 | 0.5513 |
| ROC-AUC | 0.9092 | 0.9076 |
| Brier | 0.02200 | 0.02201 |
| ECE | 0.00450 | 0.00511 |
| total policy cost | 285,780 | 292,012 |
| cost per payment | 3.3452 | 3.4182 |
| approve / review / decline | 94.92% / 2.83% / 2.25% | 95.11% / 2.93% / 1.96% |
| fraud approved / reviewed / declined | 1177 / 506 / 1311 | 1210 / 560 / 1224 |

Cost difference (champion minus challenger): -6,232; one-sided 95% lower bound -15,074; the challenger was cheaper in 9.7% of 2,000 day-block resamples.

## Gates

| Gate | Result | Value | Threshold |
|---|---|---:|---:|
| cost_improvement | **FAIL** | -0.021806 | 0.01 |
| cost_significance | **FAIL** | -15074 | 0 |
| review_queue_within_limit | pass | 0.029346 | 0.03 |
| calibration | pass | 0.005108 | 0.0064961 |
| ranking | pass | -0.0020313 | -0.005 |
| feature_version | pass |  |  |

**Decision: rejected.** Failed: cost_improvement, cost_significance.

- Costs use the dataset truth (simulation oracle); production needs shadow mode (Phase 8).
- Both models are scored offline on one simulated period.
