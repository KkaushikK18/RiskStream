# IEEE-CIS: second dataset (offline)

IEEE-CIS Fraud Detection (Vesta Corporation, Kaggle 2019) is real, anonymized
e-commerce card data. It is used here **offline only**: data checks, features,
training and evaluation. The scoring API, streaming and Redis stay on PaySim
(see "Why offline first" in `workflow.md` and ADR 0011).

> IEEE-CIS is real but anonymized: column meanings are partly hidden, the costs in
> `configs/thresholds.yaml` are assumptions, and results apply to this dataset only.
> Kaggle competition data: kept in `data/raw/ieee-cis/` (git-ignored), never redistributed.

## Commands

No Docker needed. MLflow must point at a local file when the container is not running:

```powershell
$env:MLFLOW_TRACKING_URI = "sqlite:///$($PWD -replace '\\','/')/mlflow.db"
python -m riskstream.cli prepare-data   --dataset ieee_cis   # 27 s
python -m riskstream.cli build-features --dataset ieee_cis   # 14 s
python -m riskstream.cli train          --dataset ieee_cis   # 55 min, peak 1.9-2.5 GB
python -m riskstream.cli tune-policy    --dataset ieee_cis   # policy file + report
```

## Data

| | |
|---|---|
| Files used | `train_transaction.csv` (590,540 rows, 394 columns) joined with `train_identity.csv` (144,233 rows, 41 columns) on TransactionID. `test_*.csv` has no labels and is not used. |
| Time | `TransactionDT` is seconds from an undisclosed reference; `day = (TransactionDT - 86400) // 86400` runs 0-181 |
| Fraud | 20,663 of 590,540 (3.50%) |
| Validation | 590,537 valid; **3 rejected** as exact duplicate records (same second, amount, card and every other field, consecutive TransactionIDs). All structural checks pass: unique ids, every identity row matches a transaction, time never goes backwards in file order. |
| Split (by day) | train 0-120: 417,558 rows, 3.53% fraud; val 121-150: 83,654, 3.38%; test 151-181: 89,325, 3.49%. 89.7% of validation and 87.8% of test card1 values also appear in training. |

Key EDA facts (`reports/eda/ieee_cis/eda_summary.md`): fraud rate differs a lot by
product (C 11.7%, W 2.0%), by identity presence (7.9% with identity data, 2.1% without)
and by device (mobile 10.2%, desktop 6.5%, missing 2.1%). Missing values are common:
D columns 58%, V columns 43%, identity columns 85% on average.

## Features (version `ieee-1.1.0`, 442 in the full set)

Code: `src/riskstream/features/ieee_cis.py`; config: `configs/ieee_cis_features.yaml`.

| Group | Count | What |
|---|---:|---|
| transaction, time | 5 | amount, log amount, cents, hour of day, day of week (relative to the unknown reference) |
| card / address | 8 | card1-3, card5, addr1-2, dist1-2 |
| Vesta C, D, M | 37 | counts, time deltas, match flags (T/F to 1/0) |
| Vesta V | 281 | of 339: 1 constant and 57 near-duplicates (|r| > 0.95 within missing-pattern groups) dropped, chosen on training rows only |
| identity | 24 | has_identity plus 23 numeric id fields |
| category encodings | 52 | 23 string columns as frequency-rank code and frequency, plus 6 id columns as frequency; vocabularies fitted on **training rows only** and saved in `encoders.json` |
| uid behaviour | 21 | per client `uid` (card1 + addr1 + first-seen day from D1): count, sum, mean, log-amount std and z-score, ratio to mean over 1, 7, 30 days, plus all-time count, hours since last, activity ratio. (card1 behaviour was removed in 1.1.0.) |
| uid novelty | 14 | per client, for product, both email domains, device type, device, OS, browser: share of earlier transactions with the same value, and a never-used-before flag |

Point-in-time rule: a window of W days for a transaction at second t covers the entity's
transactions in [t - W days, t - 1 s]. Transactions in the same second, including the
transaction itself, are excluded, and labels are never read. A brute-force recomputation
on 300 random real transactions matched all 2,256 checked values.

Feature sets: `full`; `linear` (no integer codes, for logistic regression);
`no_behavior` (none of our history features; the selected one); ablations `no_vesta_v`,
`no_novelty`.

## Results: current model (feature version `ieee-1.1.0`, run `20261124083727-ieee_cis`)

Validation was used for every choice: hyperparameters, feature set, calibration,
thresholds and model selection.

| model | feature set | features | val PR-AUC | val ROC-AUC | recall @ 0.1% FPR |
|---|---|---:|---:|---:|---:|
| **lightgbm_no_behavior** (selected) | no_behavior | 407 | **0.624** | 0.930 | 25.9% |
| lightgbm | full | 442 | 0.611 | 0.927 | 24.0% |
| lightgbm_no_vesta_v (ablation) | no_vesta_v | 161 | 0.610 | 0.928 | 25.7% |
| xgboost | full | 442 | 0.582 | 0.931 | 23.8% |
| random_forest | full | 442 | 0.458 | 0.888 | 15.2% |
| logistic_regression | linear | 419 | 0.443 | 0.860 | 15.0% |
| decision_tree | full | 442 | 0.385 | 0.851 | 15.6% |
| isolation_forest (unsupervised) | full | 442 | 0.123 | | |

Selected candidate on the test set (fraud prevalence 3.49%), compared with the
`ieee-1.0.0` model:

| metric | v1.1 validation | **v1.1 test** | v1.0 test |
|---|---:|---:|---:|
| PR-AUC | 0.624 | **0.556** | 0.530 |
| ROC-AUC | 0.930 | 0.910 | 0.911 |
| recall at 0.1% FPR | 25.9% | 23.5% | 20.5% |
| recall at 1% FPR | 54.8% | 47.8% | 43.4% |
| precision@500 | 94.6% | 92.6% | 93.2% |
| approve / review / decline with the PaySim costs (superseded) | 94.5 / 1.8 / 3.7% | 93.5 / 2.1 / 4.4% | 94.0 / 2.6 / 3.4% |
| fraud reviewed or declined with the PaySim costs (superseded) | 1,949 of 2,828 | 2,047 of 3,114 (65.7%) | 1,924 (61.8%) |

PR-AUC, ROC-AUC and recall do not depend on costs. The last two rows came from the
PaySim cost assumptions the training run used. They are replaced by the e-commerce
costs in [Decision policy](#decision-policy-and-cost-assumptions) below.

**The test set has now been used twice**: once for the v1.0 candidate and once for this
one. The v1.1 decision was made on validation only (the experiment below never read the
test split), but a second look at test still makes its number slightly optimistic.
A clean estimate needs new, later data, which Phase 7's delayed labels will provide.

Compare PaySim: test PR-AUC 0.9999 with balance features, 0.62 without. For reference
only: the winning Kaggle solution scored about 0.946 ROC-AUC on the competition's private
leaderboard, with heavy client-level feature work. That test period and metric are not
comparable with this split.

Decision policy: see the next section.

## Decision policy and cost assumptions

The policy turns a fraud probability into APPROVE, REVIEW or DECLINE by minimizing expected
cost on validation. It is versioned separately from the model, so changing a cost means
re-running `tune-policy`, not retraining. IEEE-CIS has its own cost file,
`configs/thresholds_ieee_cis.yaml` (policy `ieee-1.0.0`); PaySim keeps `configs/thresholds.yaml`.
Reasoning and rejected alternatives: [ADR 0012](decisions/0012-ieee-cis-cost-assumptions.md).

Perspective: an online merchant, card-not-present, in USD. Every number is sourced, derived
from stated inputs, or assumed, and none is a measurement of this project. The values were
fixed from the sources before the policy was evaluated on validation or test data, and were
not changed afterwards.

| cost | value | kind | where it comes from |
|---|---|---|---|
| fraud approved: order value | 1.0 x amount | assumed (convention) | the order is charged back, so its value is lost |
| fraud approved: fixed | 25 USD | sourced range | chargeback fee: 0-30 USD at major processors, 20-50 and 20-100 USD in other ranges ([Chargeflow](https://chargeflow.io/blog/chargeback-fees/), [ClearSale](https://www.clear.sale/blog/chargeback-fees-what-do-chargebacks-cost), [Chargebacks911](https://chargebacks911.com/chargeback-management/chargeback-fees/how-much-is-a-chargeback-fee/)) |
| legitimate declined: margin | 0.33 x amount | sourced | average retail gross margin 33.18% (NYU Stern, via [Shopify](https://www.shopify.com/au/blog/products-with-high-profit-margins)) |
| legitimate declined: fixed | 20 USD | derived | 0.35 churn x 2 future orders x 68.50 median order x 0.33 margin + 4 support = 19.82. Churn 27-42% in surveys ([ClearSale](https://www.clear.sale/blog/everything-you-need-to-know-about-false-declines), [Corgi Labs](https://www.corgilabs.ai/insights/how-a-15-decline-rate-compounds-into-an-18-revenue-loss)); 2 future orders is assumed |
| one manual review | 7 USD | derived | 10 minutes x 40 USD/h = 6.67. 5-10 minutes typical ([Forter](https://www.forter.com/blog/how-manual-reviews-negatively-affect-order-fulfillment/)); 40-45 USD/h loaded cost in vendor examples ([Pipl](https://pipl.com/learning-center/blog/manual-fraud-review-trust-insights), [Sift](https://sift.com/blog/verification-calls/)) |
| reviewers stop fraud | 95% | assumed | no published figure found |
| review queue limit | 3% of payments | derived | 2 analysts x 8 h x 6 reviews/h = 96/day on 3,245 payments/day (measured) = 2.96% |

Measured inputs, checked against the data: median legitimate order 68.50 USD, median
fraud 75.00 USD (so a median fraud costs 100 USD), 590,537 payments over 182 days.
`tests/unit/test_cost_assumptions.py` recomputes every derived number from its inputs.

LexisNexis reports 4.61 USD of total cost per 1 USD of fraud in the US (5.13 in its 2026
study), but that counts operating, legal and reputational costs that one decision does not
change, so it is a scenario below, not the baseline.

Policy file: `models/policies/20261124083727-ieee_cis-lightgbm_no_behavior/policy-ieee-1.0.0-20261204091136.json`
(status `unapproved`). REVIEW at p >= 0.128, DECLINE at p >= 0.529. It replaces the earlier
PaySim-cost policy (`policy-2.0.0-20261124100720.json`).

| | validation (tuning) | test (thresholds fixed) |
|---|---:|---:|
| approve / review / decline | 95.3 / 3.0 / 1.8% | 94.4 / 3.7 / 1.9% |
| fraud approved / reviewed / declined | 972 / 652 / 1,204 | 1,151 / 709 / 1,254 |
| fraud reviewed or declined | 65.6% of 2,828 | 63.0% of 3,114 |
| share of fraud amount stopped | 63.4% | 58.9% |
| cost reduction vs approving everything | 56.8% | 50.0% |
| cost per 1,000 payments | | 3,106 USD |

Same model, same test data, both scored under the new costs: the old PaySim-cost
thresholds (REVIEW 0.106, DECLINE 0.176) cost 377,224 USD on test and the new ones 277,479
USD (grid 1,200 for the new thresholds). The old thresholds decline too much (4.4% of
payments) for costs where a false decline is cheaper than a missed fraud.

**What the sensitivity analysis shows** (each scenario is re-optimized; full table in
`reports/policy/`):

- **The review queue limit matters most.** The optimizer fills the queue up to its limit in every
  scenario up to 6% (at 10% it uses 9.3%). Fraud amount stopped is 53.5% at a 1% queue, 63.4% at 3%, 72.2% at 6% and 77.5% at 10%.
  Staffing is the decision to settle first.
- **On test the queue is over capacity**: 3.73% of payments are reviewed against a 3% limit,
  because test scores shifted after the thresholds were fixed. Review volume has to be
  monitored in production (Phase 7), not assumed.
- **Fraud cost matters next.** At 4.61 USD per 1 USD of fraud, the policy declines 4.2% of
  payments and stops 73.4% of fraud amount (REVIEW 0.075, DECLINE 0.149).
- **The false-decline fixed cost matters less**: 10 USD gives the same thresholds as 20;
  45 USD moves DECLINE from 0.53 to 0.66 (declines 1.5% of payments).
- **Review cost and reviewer accuracy do not change the thresholds much** (20 USD per
  review gives the same thresholds; 80% reviewer accuracy lowers DECLINE to 0.43).

A threshold-search check found that 300 grid steps were too coarse (about 140 payments
apart at 3.5% fraud): 1,200 steps lowered validation cost by 1.0%, and 4,800 gained only
0.2% more while the decline threshold moved from 0.53 to 0.68, which is noise. The grid is
now 1,200 for IEEE-CIS.

The bundle metadata (`decision_thresholds`) and the training report still show the
PaySim-cost thresholds from the training run; the policy file above is the one to use.

## Behaviour features (v1.1.0)

In `ieee-1.0.0`, removing our 42 behaviour features *raised* validation PR-AUC (0.624 vs
0.595, same hyperparameters). This section records how that was investigated and fixed.

**Method.** `scripts/ieee_behavior_experiment.py` trains LightGBM with the same two
hyperparameter sets (from the v1.0 tuning run) on each feature variant, and compares
validation PR-AUC with a paired bootstrap (300 resamples) against the baseline. It never
reads the test split. Reports: `reports/experiments/ieee_behavior_round{1,2,3}.md`.

**Step 1: test the drift explanation.** A train-vs-validation PSI showed which features
shift: `card1_txn_count_all` (PSI 0.24; median 219 in train, 695 in validation),
`card1_activity_ratio_1d_30d` (0.19), `uid_txn_count_all` (0.13) and
`uid_hours_since_last_txn` (0.10). Windowed amounts, means and z-scores barely move
(PSI < 0.03).

| variant (round 1) | val PR-AUC | vs v1.0 full, 95% CI |
|---|---:|---|
| A: v1.0 full | 0.600 | baseline |
| B: no behaviour features | 0.617 | +0.018 [+0.013, +0.023] |
| C: drop the drifting "since start" features, cap hours-since-last at 30 days | 0.594 | -0.005 [-0.008, -0.002] |
| D: C, and drop the first 30 training days (incomplete 30-day windows) | 0.588 | -0.012 [-0.017, -0.008] |
| F: uid features only (C rules, warm-up) | 0.603 | +0.004 [-0.001, +0.009] |

Removing the drifting features did **not** help. So the first explanation (drift with
traffic volume) was wrong, or at least not the main cause. Dropping the warm-up days
only removes training data.

**Step 2: which entity hurts, and is it redundancy with Vesta's features?**

| variant (round 2) | val PR-AUC | vs v1.0 full, 95% CI |
|---|---:|---|
| K: uid behaviour only (card1 behaviour removed) | 0.612 | +0.013 [+0.009, +0.018] |
| J: no V columns, card1 + uid behaviour | 0.591 | -0.009 [-0.015, -0.004] |
| I: no V columns, uid behaviour only | 0.608 | +0.009 [+0.003, +0.016] |
| H: no V columns, no behaviour | 0.612 | +0.013 [+0.006, +0.020] |

The **card1 behaviour features are the problem** (K vs A, J vs I), whether or not the V
columns are present. card1 is a group of many card holders, so its aggregates mix
thousands of clients; the model fits group patterns that do not hold in later weeks.
The uid (one client) features are neutral: about the same with or without them (I vs H).

**Step 3: new client-level "novelty" features.** For each client: the share of earlier
transactions with the same product, email domains, device type, device, OS and browser,
and a "never used before" flag. They were checked against a brute-force recomputation
(0 mismatches in 2,100 values).

| variant (round 3, v1.1 tables) | val PR-AUC | vs v1.1 full, 95% CI |
|---|---:|---|
| v1.1 full (uid behaviour + novelty) | 0.610 | baseline |
| without novelty | 0.609 | +0.000 [-0.003, +0.003] |
| without any of our behaviour features | 0.617 | +0.008 [+0.004, +0.011] |

Novelty adds nothing measurable either.

**What v1.1.0 changed.**
- The card1 behaviour features are removed. They were harmful (round 2).
- The uid behaviour and novelty features stay in the feature tables and in the `full`
  set, so they remain measurable.
- The feature set became a tuned choice. `lightgbm` (full) and `lightgbm_no_behavior` get
  the same 10 hyperparameter trials, both are eligible, and selection on validation
  PR-AUC decides. It chose `no_behavior`.

**Conclusion.** On this dataset, our own history features do not add to what Vesta's
C (counts), D (time deltas) and V columns already provide; those are built by the payment
provider from the full transaction history, which we never see. This is a negative
result and is reported as one. The behaviour code still matters for the planned online
version: there, the provider's columns would not exist, and features computed from our
own history would be the only way to know a client's past.

## Next

- Phase 7 uses both datasets for drift and retraining; new labelled periods will give a
  clean test estimate.
- Serving IEEE-CIS online (new API schema, Redis features) is optional, after Phase 8.
- Replace the sourced and assumed costs with a merchant's real figures, then re-run
  `tune-policy`; the policy stays `unapproved` until the owner signs off.
