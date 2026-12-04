# Decision policy ieee-1.0.0 for model 20261124083727-ieee_cis-lightgbm_no_behavior

> IEEE-CIS is real but anonymized: column meanings are partly hidden, the costs in configs/thresholds.yaml are assumptions, and results apply to this dataset only. The costs are assumptions, not business-approved figures.

- Owner: unassigned (portfolio project: sourced and assumed figures, not business-approved). Approval status: **unapproved**.
- Thresholds chosen on validation (83,654 rows, 2,828 fraud): REVIEW at p >= 0.1279, DECLINE at p >= 0.5291.
- Costs: fraud approved = 25 + 1 x amount; legitimate declined = 20 + 0.33 x amount; review = 7; reviews stop 95% of fraud; review queue <= 3% of traffic.

## Outcomes

| | validation (tuning) | test (thresholds fixed) |
|---|---:|---:|
| approve rate | 95.29% | 94.38% |
| review rate | 2.96% | 3.73% |
| decline rate | 1.75% | 1.89% |
| fraud approved | 972 | 1,151 |
| fraud reviewed | 652 | 709 |
| fraud declined | 1,204 | 1,254 |
| legitimate payments declined, cost | 16,754 | 26,053 |
| total policy cost | 224,884 | 277,479 |
| share of fraud amount stopped | 63.37% | 58.92% |

## Where each cost comes from

| parameter | value | kind | basis |
|---|---:|---|---|
| `fraud_loss_amount_fraction` | 1 | assumed (convention) | A confirmed fraud is charged back, so the merchant loses the order value. LexisNexis' full multiplier is tested as a scenario instead, because it also counts operating costs that one decision does not change. [1](https://risk.lexisnexis.com/about-us/press-room/press-release/20250402-tcof-ecommerce-and-retail) |
| `fraud_loss_fixed` | 25 | sourced range | Chargeback fee per dispute is 0-30 USD at major processors and 20-50 or 20-100 USD in other published ranges. 25 sits inside all three. [1](https://chargeflow.io/blog/chargeback-fees/) [2](https://www.clear.sale/blog/chargeback-fees-what-do-chargebacks-cost) [3](https://chargebacks911.com/chargeback-management/chargeback-fees/how-much-is-a-chargeback-fee/) |
| `false_decline_amount_fraction` | 0.33 | sourced | Average retail gross margin 33.18% (NYU Stern, as cited by Shopify). Direct-to-consumer brands report 60-75%; tested as a scenario. [1](https://www.shopify.com/au/blog/products-with-high-profit-margins) |
| `false_decline_cost` | 20 | derived | 0.35 churn x 2 future orders x 68.50 median order x 0.33 margin + 4 support contact = 19.82, rounded to 20. Churn range in surveys is 27-42%; the 2 future orders is an assumption, so this is the least certain cost. [1](https://www.clear.sale/blog/everything-you-need-to-know-about-false-declines) [2](https://www.corgilabs.ai/insights/how-a-15-decline-rate-compounds-into-an-18-revenue-loss) |
| `review_cost` | 7 | derived | 10 minutes x 40 USD per hour = 6.67, rounded to 7. Published illustrations give 3-7 USD (5-10 min at 40 USD/h) and 7.50 USD (10 min at 45 USD/h). [1](https://pipl.com/learning-center/blog/manual-fraud-review-trust-insights) [2](https://sift.com/blog/verification-calls/) [3](https://www.forter.com/blog/how-manual-reviews-negatively-affect-order-fulfillment/) |
| `review_fraud_catch_rate` | 0.95 | assumed | No published figure found. Unchanged from the PaySim policy. Tested at 0.80.  |
| `max_review_rate` | 0.03 | derived (staffing) | 2 analysts x 8 h x 6 reviews per hour = 96 reviews per day, on an average of 3,245 payments per day = 2.96%, rounded to 3%. Merchants reviewed 10-15% of orders in a 2015 MRC survey; tested as a scenario. [1](https://www.ravelin.com/blog/are-you-spending-too-much-time-on-manual-review) |

Currency: USD. These are not this project's measurements; the policy owner (finance and fraud operations) must replace them before approval.

## Sensitivity to the cost assumptions (validation)

Each row re-optimizes thresholds under one changed assumption. If outcomes swing a lot, the business needs to pin that number down before the policy is trusted. Total cost is not comparable between rows (the cost matrix differs); compare rates and the cost reduction against approving everything under the same row's costs.

| scenario | change | queue limit | REVIEW at | DECLINE at | approve | review | decline | fraud approved | fraud amount stopped | cost reduction vs approve-all |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| baseline | none | 3% | 0.1279 | 0.5291 | 95.29% | 2.96% | 1.75% | 972 | 63.37% | 56.82% |
| paysim_costs | fraud_loss_fixed=0.0, fraud_loss_amount_fraction=1.0, false_decline_cost=25.0, false_decline_amount_fraction=0.02, review_cost=5.0, review_fraud_catch_rate=0.95, max_review_rate=0.02 | 2% | 0.1062 | 0.1854 | 94.50% | 1.96% | 3.55% | 882 | 67.94% | 58.02% |
| fraud_total_cost_4_61x | fraud_loss_fixed=0.0, fraud_loss_amount_fraction=4.61 | 3% | 0.0753 | 0.1487 | 92.87% | 2.96% | 4.17% | 742 | 73.37% | 65.90% |
| fraud_goods_cost_only | fraud_loss_amount_fraction=0.67 | 3% | 0.1387 | 0.6637 | 95.58% | 2.96% | 1.46% | 1011 | 61.87% | 54.90% |
| low_churn_cost | false_decline_cost=10.0 | 3% | 0.1279 | 0.5291 | 95.29% | 2.96% | 1.75% | 972 | 63.37% | 57.33% |
| high_churn_cost | false_decline_cost=45.0 | 3% | 0.1387 | 0.6637 | 95.58% | 2.96% | 1.46% | 1011 | 61.80% | 56.00% |
| high_margin_merchant | false_decline_amount_fraction=0.65 | 3% | 0.1387 | 0.6637 | 95.58% | 2.96% | 1.46% | 1011 | 61.80% | 55.85% |
| slow_reviews | review_cost=20.0 | 3% | 0.1279 | 0.5291 | 95.29% | 2.96% | 1.75% | 972 | 63.37% | 50.64% |
| weaker_reviewers | review_fraud_catch_rate=0.8 | 3% | 0.1191 | 0.4261 | 94.99% | 2.96% | 2.04% | 938 | 61.37% | 52.68% |
| review_capacity_1pct | max_review_rate=0.01 | 1% | 0.2371 | 0.4261 | 97.00% | 0.96% | 2.04% | 1233 | 53.48% | 47.05% |
| review_capacity_6pct | max_review_rate=0.06 | 6% | 0.0721 | 0.6824 | 92.62% | 5.96% | 1.42% | 727 | 72.17% | 63.99% |
| review_capacity_10pct | max_review_rate=0.1 | 10% | 0.0457 | 0.7924 | 89.53% | 9.30% | 1.17% | 566 | 77.46% | 66.15% |
