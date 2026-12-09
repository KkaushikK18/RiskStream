# Performance on matured labels: ieee_cis-20261124083727-ieee_cis-lightgbm_no_behavior-ieee-1.1.0-maturity240h

> The labels are simulated (`configs/labels.yaml`), not real chargebacks. The oracle uses the dataset's ground truth and exists only in a simulation. On IEEE-CIS the validation weeks are the period the policy thresholds were tuned on, so those numbers are optimistic. PaySim has almost no fraud labels (the live model declined every fraud payment), so meaningful runs use IEEE-CIS.

- As of 2026-07-01T23:58:51+00:00; a payment is matured 240 hours after its event time; weeks with fewer than 200 matured payments show counts only.
- Review queue limit: 3.0%.

## Overall

- Payments 172,979; matured 146,835; excluded as unmatured 26,144; observed (APPROVE or REVIEW) 143,880; known fraud labels 2,634.
- Review share 2.51%.

| metric | observed | oracle | bias (oracle - observed) |
|---|---:|---:|---:|
| REVIEW precision | 22.5% | 22.6% | 0.0% |
| recall of REVIEW | 30.3% | 16.5% | -13.8% |
| recall of REVIEW + DECLINE | n/a | 61.4% | n/a |
| precision of REVIEW + DECLINE | n/a | 45.9% | n/a |
| expected cost per matured payment | 2.5487 | 2.9343 | 0.3856 |

## Calibration (all matured payments)

| view | mean predicted | observed rate | gap | Brier | ECE |
|---|---:|---:|---:|---:|---:|
| observed | 1.925% | 1.831% | 0.095% | 0.01634 | 0.00145 |
| oracle | 3.475% | 3.308% | 0.167% | 0.01962 | 0.00240 |

The observed view leaves out declined payments (high scores, never labelled), so its mean predicted probability and fraud rate are lower than the oracle's.

## By scoring week

| week | period | payments | matured | excluded | review share | observed prec | oracle prec | observed recall | oracle recall (flagged) | observed cost/pay | oracle cost/pay | calib gap (oracle) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 2026-04-30 | val | 16,617 | 16,617 | 0 | 1.88% | 23.1% | 23.1% | 37.7% | 77.6% | 1.9453 | 2.3147 | 0.539% |
| 2026-05-07 | val | 19,257 | 19,257 | 0 | 2.11% | 32.7% | 32.7% | 34.1% | 64.6% | 2.7629 | 3.0906 | -0.253% |
| 2026-05-14 | val | 18,572 | 18,572 | 0 | 2.02% | 25.0% | 25.0% | 27.6% | 59.6% | 2.8100 | 3.0373 | -0.131% |
| 2026-05-21 | val | 18,549 | 18,549 | 0 | 2.41% | 25.3% | 25.3% | 27.8% | 54.1% | 3.0583 | 3.3974 | -0.294% |
| 2026-05-28 | test/val | 21,443 | 21,443 | 0 | 2.57% | 20.1% | 20.1% | 31.5% | 63.5% | 2.3010 | 2.6331 | 0.254% |
| 2026-06-04 | test | 19,811 | 19,811 | 0 | 2.75% | 18.2% | 18.2% | 30.4% | 59.8% | 2.3074 | 2.6882 | 0.625% |
| 2026-06-11 | test | 21,038 | 21,038 | 0 | 3.10% (over limit) | 18.6% | 18.6% | 28.9% | 56.7% | 2.6388 | 3.2077 | 0.413% |
| 2026-06-18 | test | 19,940 | 11,548 | 8,392 | 2.58% | 22.0% | 22.4% | 26.2% | 55.7% | 2.5309 | 3.1398 | 0.160% |
| 2026-06-25 | test | 17,752 | 0 | 17,752 | 3.03% (over limit) | n/a | n/a | n/a | n/a | n/a | n/a | n/a |
