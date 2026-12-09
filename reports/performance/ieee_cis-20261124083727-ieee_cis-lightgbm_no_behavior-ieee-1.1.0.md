# Performance on matured labels: ieee_cis-20261124083727-ieee_cis-lightgbm_no_behavior-ieee-1.1.0

> The labels are simulated (`configs/labels.yaml`), not real chargebacks. The oracle uses the dataset's ground truth and exists only in a simulation. On IEEE-CIS the validation weeks are the period the policy thresholds were tuned on, so those numbers are optimistic. PaySim has almost no fraud labels (the live model declined every fraud payment), so meaningful runs use IEEE-CIS.

- As of 2026-07-01T23:58:51+00:00; a payment is matured 720 hours after its event time; weeks with fewer than 200 matured payments show counts only.
- Review queue limit: 3.0%.

## Overall

- Payments 172,979; matured 87,549; excluded as unmatured 85,430; observed (APPROVE or REVIEW) 85,802; known fraud labels 1,570.
- Review share 2.51%.

| metric | observed | oracle | bias (oracle - observed) |
|---|---:|---:|---:|
| REVIEW precision | 25.4% | 25.4% | 0.0% |
| recall of REVIEW | 31.1% | 16.6% | -14.5% |
| recall of REVIEW + DECLINE | n/a | 63.3% | n/a |
| precision of REVIEW + DECLINE | n/a | 50.8% | n/a |
| expected cost per matured payment | 2.5902 | 2.9050 | 0.3148 |

## Calibration (all matured payments)

| view | mean predicted | observed rate | gap | Brier | ECE |
|---|---:|---:|---:|---:|---:|
| observed | 1.822% | 1.830% | -0.007% | 0.01605 | 0.00204 |
| oracle | 3.367% | 3.367% | -0.001% | 0.01871 | 0.00199 |

The observed view leaves out declined payments (high scores, never labelled), so its mean predicted probability and fraud rate are lower than the oracle's.

## By scoring week

| week | period | payments | matured | excluded | review share | observed prec | oracle prec | observed recall | oracle recall (flagged) | observed cost/pay | oracle cost/pay | calib gap (oracle) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-04-30 | val | 16,617 | 16,617 | 0 | 1.88% | 23.1% | 23.1% | 37.7% | 77.6% | 1.9453 | 2.3147 | 0.539% |
| 2026-05-07 | val | 19,257 | 19,257 | 0 | 2.11% | 32.7% | 32.7% | 34.1% | 64.6% | 2.7629 | 3.0906 | -0.253% |
| 2026-05-14 | val | 18,572 | 18,572 | 0 | 2.02% | 25.0% | 25.0% | 27.6% | 59.6% | 2.8100 | 3.0373 | -0.131% |
| 2026-05-21 | val | 18,549 | 18,549 | 0 | 2.41% | 25.3% | 25.3% | 27.8% | 54.1% | 3.0583 | 3.3974 | -0.294% |
| 2026-05-28 | test/val | 21,443 | 14,554 | 6,889 | 2.57% | 19.9% | 19.9% | 31.4% | 62.3% | 2.2208 | 2.5371 | 0.257% |
| 2026-06-04 | test | 19,811 | 0 | 19,811 | 2.75% | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 2026-06-11 | test | 21,038 | 0 | 21,038 | 3.10% (over limit) | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 2026-06-18 | test | 19,940 | 0 | 19,940 | 2.58% | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
| 2026-06-25 | test | 17,752 | 0 | 17,752 | 3.03% (over limit) | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
