# Decision policy ieee-1.1.0 for model 20261124083727-ieee_cis-lightgbm_no_behavior

> IEEE-CIS is real but anonymized: column meanings are partly hidden, the costs in configs/thresholds.yaml are assumptions, and results apply to this dataset only. The costs are assumptions, not business-approved figures.

- Owner: unassigned (portfolio project: sourced and assumed figures, not business-approved). Approval status: **unapproved**.
- Thresholds chosen on validation (83,654 rows, 2,828 fraud): REVIEW at p >= 0.1472, DECLINE at p >= 0.4395.
- Costs: fraud approved = 25 + 1 x amount; legitimate declined = 20 + 0.33 x amount; review = 7; reviews stop 95% of fraud; review queue limit 3.0% of traffic; thresholds planned for 2.25% (25% headroom).

## Outcomes

| | validation (tuning) | test (thresholds fixed) |
|---|---:|---:|
| approve rate | 95.79% | 94.98% |
| review rate | 2.21% | 2.79% |
| decline rate | 2.00% | 2.23% |
| fraud approved | 1,037 | 1,222 |
| fraud reviewed | 473 | 521 |
| fraud declined | 1,318 | 1,371 |
| legitimate payments declined, cost | 26,200 | 40,748 |
| total policy cost | 240,133 | 299,978 |
| share of fraud amount stopped | 61.41% | 56.45% |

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
| baseline | none | 3% | 2.25% | 0.1472 | 0.4395 | 95.79% | 2.21% | 2.00% | 1037 | 61.41% | 53.90% |
| paysim_costs | fraud_loss_fixed=0.0, fraud_loss_amount_fraction=1.0, false_decline_cost=25.0, false_decline_amount_fraction=0.02, review_cost=5.0, review_fraud_catch_rate=0.95, max_review_rate=0.02 | 2% | 1.50% | 0.0988 | 0.1421 | 94.20% | 1.46% | 4.34% | 852 | 69.38% | 56.42% |
| fraud_total_cost_4_61x | fraud_loss_fixed=0.0, fraud_loss_amount_fraction=4.61 | 3% | 2.25% | 0.0797 | 0.1312 | 93.16% | 2.21% | 4.63% | 763 | 72.84% | 64.31% |
| fraud_goods_cost_only | fraud_loss_amount_fraction=0.67 | 3% | 2.25% | 0.1796 | 0.6824 | 96.37% | 2.21% | 1.42% | 1117 | 57.42% | 51.89% |
| low_churn_cost | false_decline_cost=10.0 | 3% | 2.25% | 0.1472 | 0.4395 | 95.79% | 2.21% | 2.00% | 1037 | 61.41% | 54.58% |
| high_churn_cost | false_decline_cost=45.0 | 3% | 2.25% | 0.1589 | 0.5291 | 96.04% | 2.21% | 1.75% | 1072 | 59.59% | 52.63% |
| high_margin_merchant | false_decline_amount_fraction=0.65 | 3% | 2.25% | 0.1796 | 0.6824 | 96.37% | 2.21% | 1.42% | 1117 | 57.30% | 52.52% |
| slow_reviews | review_cost=20.0 | 3% | 2.25% | 0.1472 | 0.4395 | 95.79% | 2.21% | 2.00% | 1037 | 61.41% | 49.28% |
| weaker_reviewers | review_fraud_catch_rate=0.8 | 3% | 2.25% | 0.1472 | 0.4395 | 95.79% | 2.21% | 2.00% | 1037 | 58.27% | 50.76% |
| no_headroom | review_queue_headroom=0.0 | 3% | 3.00% | 0.1279 | 0.5291 | 95.29% | 2.96% | 1.75% | 972 | 63.37% | 56.82% |
| review_capacity_1pct | max_review_rate=0.01 | 1% | 0.75% | 0.2371 | 0.3569 | 97.00% | 0.71% | 2.29% | 1233 | 53.67% | 45.40% |
| review_capacity_6pct | max_review_rate=0.06 | 6% | 4.50% | 0.0968 | 0.6824 | 94.12% | 4.46% | 1.42% | 843 | 68.05% | 61.56% |
| review_capacity_10pct | max_review_rate=0.1 | 10% | 7.50% | 0.0567 | 0.6824 | 91.12% | 7.46% | 1.42% | 648 | 74.74% | 64.88% |
