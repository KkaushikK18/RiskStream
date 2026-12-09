# Decision policy ieee-1.1.0 for model 20261209070706-ieee_cis-retrain-lightgbm_no_behavior

> IEEE-CIS is real but anonymized: column meanings are partly hidden, the costs in configs/thresholds.yaml are assumptions, and results apply to this dataset only. The costs are assumptions, not business-approved figures.

- Owner: unassigned (portfolio project: sourced and assumed figures, not business-approved). Approval status: **unapproved**.
- Thresholds chosen on validation (85,043 rows, 2,884 fraud): REVIEW at p >= 0.1590, DECLINE at p >= 0.5136.
- Costs: fraud approved = 25 + 1 x amount; legitimate declined = 20 + 0.33 x amount; review = 7; reviews stop 95% of fraud; review queue limit 3.0% of traffic; thresholds planned for 2.25% (25% headroom).

## Outcomes

| | validation (tuning) |
|---|---:|
| approve rate | 96.00% |
| review rate | 2.21% |
| decline rate | 1.79% |
| fraud approved | 1,116 |
| fraud reviewed | 531 |
| fraud declined | 1,237 |
| legitimate payments declined, cost | 18,013 |
| total policy cost | 255,696 |
| share of fraud amount stopped | 57.79% |

## Where each cost comes from

| parameter | value | kind | basis |
|---|---:|---|---|
| `fraud_loss_amount_fraction` | 1 | assumed (convention) | A confirmed fraud is charged back, so the merchant loses the order value. LexisNexis' full multiplier is tested as a scenario instead, because it also counts operating costs that one decision does not change. [1](https://risk.lexisnexis.com/about-us/press-room/press-release/20250402-tcof-ecommerce-and-retail) |
| `fraud_loss_fixed` | 25 | sourced range | Chargeback fee per dispute is 0-30 USD at major processors and 20-50 or 20-100 USD in other published ranges. 25 sits inside all three. [1](https://chargeflow.io/blog/chargeback-fees/) [2](https://www.clear.sale/blog/chargeback-fees-what-do-chargebacks-cost) [3](https://chargebacks911.com/chargeback-management/chargeback-fees/how-much-is-a-chargeback-fee/) |
| `false_decline_amount_fraction` | 0.33 | sourced | Average retail gross margin 33.18% (NYU Stern, as cited by Shopify). Direct-to-consumer brands report 60-75%; tested as a scenario. [1](https://www.shopify.com/au/blog/products-with-high-profit-margins) |
| `false_decline_cost` | 20 | derived | 0.35 churn x 2 future orders x 68.50 median order x 0.33 margin + 4 support contact = 19.82, rounded to 20. Churn range in surveys is 27-42%; the 2 future orders is an assumption, so this is the least certain cost. [1](https://www.clear.sale/blog/everything-you-need-to-know-about-false-declines) [2](https://www.corgilabs.ai/insights/how-a-15-decline-rate-compounds-into-an-18-revenue-loss) |
| `review_cost` | 7 | derived | 10 minutes x 40 USD per hour = 6.67, rounded to 7. Published illustrations give 3-7 USD (5-10 min at 40 USD/h) and 7.50 USD (10 min at 45 USD/h). [1](https://pipl.com/learning-center/blog/manual-fraud-review-trust-insights) [2](https://sift.com/blog/verification-calls/) [3](https://www.forter.com/blog/how-manual-reviews-negatively-affect-order-fulfillment/) |
| `review_fraud_catch_rate` | 0.95 | assumed | No published figure found. Unchanged from the PaySim policy. Tested at 0.80.  |
| `review_queue_headroom` | 0.25 | measured (validation) | Daily review share on the 30 validation days has std 0.59% and a 95th-percentile day 1.318x the mean, so 24.1% headroom keeps that day within the limit; rounded up to 25%. Measured by scripts/review_queue_analysis.py, validation split only.  |
| `max_review_rate` | 0.03 | derived (staffing) | 2 analysts x 8 h x 6 reviews per hour = 96 reviews per day, on an average of 3,245 payments per day = 2.96%, rounded to 3%. Merchants reviewed 10-15% of orders in a 2015 MRC survey; tested as a scenario. [1](https://www.ravelin.com/blog/are-you-spending-too-much-time-on-manual-review) |

Currency: USD. These are not this project's measurements; the policy owner (finance and fraud operations) must replace them before approval.

## Sensitivity to the cost assumptions (validation)

Each row re-optimizes thresholds under one changed assumption. If outcomes swing a lot, the business needs to pin that number down before the policy is trusted. Total cost is not comparable between rows (the cost matrix differs); compare rates and the cost reduction against approving everything under the same row's costs.

| scenario | change | queue limit | planned queue | REVIEW at | DECLINE at | approve | review | decline | fraud approved | fraud amount stopped | cost reduction vs approve-all |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | none | 3% | 2.25% | 0.1590 | 0.5136 | 96.00% | 2.21% | 1.79% | 1116 | 57.79% | 51.93% |
| paysim_costs | fraud_loss_fixed=0.0, fraud_loss_amount_fraction=1.0, false_decline_cost=25.0, false_decline_amount_fraction=0.02, review_cost=5.0, review_fraud_catch_rate=0.95, max_review_rate=0.02 | 2% | 1.50% | 0.1138 | 0.1755 | 94.83% | 1.46% | 3.71% | 938 | 66.17% | 55.85% |
| fraud_total_cost_4_61x | fraud_loss_fixed=0.0, fraud_loss_amount_fraction=4.61 | 3% | 2.25% | 0.0742 | 0.1185 | 92.78% | 2.21% | 5.00% | 769 | 73.50% | 63.74% |
| fraud_goods_cost_only | fraud_loss_amount_fraction=0.67 | 3% | 2.25% | 0.1755 | 0.6418 | 96.29% | 2.21% | 1.50% | 1159 | 56.12% | 50.19% |
| low_churn_cost | false_decline_cost=10.0 | 3% | 2.25% | 0.1355 | 0.3504 | 95.50% | 2.21% | 2.29% | 1034 | 61.62% | 52.67% |
| high_churn_cost | false_decline_cost=45.0 | 3% | 2.25% | 0.1755 | 0.6418 | 96.29% | 2.21% | 1.50% | 1159 | 55.95% | 50.86% |
| high_margin_merchant | false_decline_amount_fraction=0.65 | 3% | 2.25% | 0.1786 | 0.6614 | 96.33% | 2.21% | 1.46% | 1164 | 55.66% | 50.66% |
| slow_reviews | review_cost=20.0 | 3% | 2.25% | 0.1590 | 0.5136 | 96.00% | 2.21% | 1.79% | 1116 | 57.79% | 47.34% |
| weaker_reviewers | review_fraud_catch_rate=0.8 | 3% | 2.25% | 0.1355 | 0.3504 | 95.50% | 2.21% | 2.29% | 1034 | 58.80% | 48.85% |
| no_headroom | review_queue_headroom=0.0 | 3% | 3.00% | 0.1252 | 0.4950 | 95.20% | 2.96% | 1.84% | 993 | 63.28% | 56.16% |
| review_capacity_1pct | max_review_rate=0.01 | 1% | 0.75% | 0.2316 | 0.3400 | 96.96% | 0.71% | 2.34% | 1270 | 52.81% | 44.09% |
| review_capacity_6pct | max_review_rate=0.06 | 6% | 4.50% | 0.0949 | 0.6418 | 94.04% | 4.46% | 1.50% | 872 | 67.34% | 60.58% |
| review_capacity_10pct | max_review_rate=0.1 | 10% | 7.50% | 0.0599 | 0.6922 | 91.41% | 7.21% | 1.38% | 675 | 74.49% | 65.14% |
