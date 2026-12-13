# 1. What do these percentages signify?

Whenever a transaction enters RiskStream, the machine learning model processes its 407 features and generates a calibrated fraud probability between 0 and 1.

For example:

|Model output|Fraud probability|Interpretation|
|--:|--:|---|
|0.01|1%|Very low estimated fraud risk|
|0.10|10%|Low estimated fraud risk|
|0.1472|14.72%|Review threshold|
|0.25|25%|Moderate estimated fraud risk|
|0.3786|37.86%|Your demonstration transaction|
|0.4395|43.95%|Decline threshold|
|0.95|95%|Very high estimated fraud risk|

### What exactly does 14.72% mean?

Suppose we have 10,000 transactions for which the model predicts approximately 14.72% fraud probability.

If the model is well calibrated for those transactions, we would expect approximately:

- **1,472 fraudulent transactions**
- **8,528 legitimate transactions**

It is an estimated probability of fraud. It does not mean that a transaction is 14.72% fraudulent or that the model is 14.72% accurate.

# 2. How does RiskStream make decisions?

Your system has two distinct components.

```
              Incoming Transaction
                       │
                       ▼
              Machine Learning Model
                 (LightGBM)
                       │
                       ▼
            Probability Calibration
                       │
                       ▼
              Fraud Probability
                    37.86%
                       │
                       ▼
              Decision Policy
                       │
          ┌────────────┼────────────┐
          ▼            ▼            ▼
       APPROVE       REVIEW       DECLINE
```

The machine learning model estimates risk.

The decision policy determines what action to take based on that risk.

Your current policy looks like this.

```
0%             14.72%                 43.95%              100%
├─────────────────┼──────────────────────┼───────────────────┤
│                 │                      │                   │
│     APPROVE     │       REVIEW         │      DECLINE      │
│                 │                      │                   │
└─────────────────┴──────────────────────┴───────────────────┘
```

|Fraud probability|Decision|Action|
|---|---|---|
|Below 14.72%|🟢 APPROVE|Allow the transaction|
|14.72% to below 43.95%|🟡 REVIEW|Send for manual investigation|
|43.95% and above|🔴 DECLINE|Block the transaction|

The displayed percentages are rounded. The system uses full precision internally.

# 3. Where did 14.72% and 43.95% actually come from?

Your project implemented a technique called **Cost-Sensitive Decision Threshold Optimization**.

During policy tuning, the system evaluated different combinations of review and decline thresholds to find the combination with the lowest estimated financial cost while respecting operational constraints.

Your actual policy was optimized using:

|Parameter|Actual value|
|---|--:|
|Dataset|IEEE-CIS|
|Validation transactions|83,654|
|Fraudulent transactions|2,828|
|Legitimate transactions|80,826|
|Maximum manual review capacity|3%|
|Reserved operational headroom|25%|
|Planned review capacity|2.25%|

The optimizer considered the financial consequences of making different decisions.

# 4. What financial costs are considered?

This is where your project becomes especially interesting.

A fraud detection system has several competing costs.

### A. Approving a fraudulent transaction

Suppose a fraudulent transaction is worth $1,000.

Your project's assumed cost is:

```
Transaction amount        $1,000
Chargeback fee               $25
────────────────────────────────
Total estimated loss      $1,025
```

### B. Declining a legitimate transaction

Suppose a genuine customer attempts a $1,000 transaction and the system incorrectly blocks it.

Your project considers lost business, customer dissatisfaction and support costs.

```
Fixed customer loss          $20
33% of transaction amount   $330
────────────────────────────────
Total estimated cost        $350
```

### C. Sending a transaction for manual review

Manual reviews require human analysts.

Your project assumes:

- Analyst salary of $40 per hour.
- Ten minutes required per investigation.
- Approximately $7 per manual review.
- Analysts successfully identify 95% of reviewed fraudulent transactions.

These are modeling assumptions used by your project, rather than verified costs from an actual bank.

### Your actual cost matrix

|Cost parameter|Configured value|
|---|--:|
|Fraud loss|100% of transaction amount|
|Additional fraud chargeback fee|$25|
|Manual review cost|$7|
|Manual review fraud catch rate|95%|
|Fixed false decline cost|$20|
|Variable false decline cost|33% of transaction amount|

# 5. How does the optimization algorithm work?

Imagine the system trying different threshold combinations.

The following table is an **illustrative example** of the optimization process, with the selected row taken from your actual policy.

|Review threshold|Decline threshold|Estimated cost|Review workload|
|--:|--:|--:|--:|
|5%|30%|$280,000|7.5%|
|10%|40%|$255,000|4.2%|
|**14.72%**|**43.95%**|**$240,132.80**|**2.21%**|
|20%|50%|$265,000|1.8%|
|30%|70%|$310,000|0.9%|

Your actual optimizer performs the following steps:

1. Collects calibrated fraud probabilities from the validation dataset.
2. Generates candidate thresholds from the distribution of those probabilities.
3. Evaluates combinations of review and decline thresholds.
4. Calculates the resulting financial costs using known validation labels.
5. Rejects combinations that exceed the planned review capacity.
6. Selects the lowest-cost feasible combination.

Mathematically, the objective is:

\[ \text{Minimize Total Cost} = \]\[ C_{\text{approved fraud}} + C_{\text{manual review}} + C_{\text{missed fraud during review}} + C_{\text{false decline}} \]

Subject to:

\[ \text{Review Rate} \leq 2.25\% \]

This produced your actual thresholds:

```
{
  "review": 0.14721209349419356,
  "decline": 0.43954961731553316
}
```

That is why you see these unusually specific percentages instead of round numbers such as 20% and 50%.

# 6. Where did the 3% review capacity come from?

Even this was derived from operational assumptions in your project.

Suppose a company has:

|Resource|Value|
|---|--:|
|Fraud analysts|2|
|Working hours per analyst|8 hours|
|Time per investigation|10 minutes|
|Transactions per day|Approximately 3,245|

One analyst can investigate:

\[ \frac{8 \times 60}{10}=48 \]

Two analysts can investigate:

\[ 48 \times 2=96 \]

Therefore, the maximum review capacity is:

\[ \frac{96}{3245}\times100=2.96\%\approx3\% \]

Your system additionally reserves 25% of the capacity to accommodate fluctuations in daily transaction volume.

\[ 3\%\times(1-0.25)=2.25\% \]

This is the planned manual review capacity used during optimization.

**An important distinction for your viva:**

|Percentage|Meaning|
|---|---|
|14.72%|Individual transaction fraud probability cutoff for review|
|43.95%|Individual transaction fraud probability cutoff for decline|
|3%|Maximum proportion of total transactions analysts can investigate|
|2.25%|Planned proportion of total transactions sent for investigation|
|95%|Assumed effectiveness of manual fraud investigation|

These percentages represent completely different concepts.

# 7. Why decline at 43.95% when it is below 50%?

This is a question your reviewers could definitely ask.

Consider a $1,000 transaction with a predicted fraud probability of 45%.

There is still an estimated 55% probability that the transaction is legitimate.

However, the financial consequences of the two possible mistakes are different.

### Expected cost of approving

\[ 0.45\times1025=\$461.25 \]

### Expected cost of declining

\[ 0.55\times350=\$192.50 \]

|Action|Expected cost|
|---|--:|
|Approve|$461.25|
|Decline|$192.50|

Declining has a lower estimated cost than approving in this example.

Manual review could be even cheaper, but analyst capacity is limited. The system must allocate that capacity across the entire transaction population.

This example illustrates why a decision threshold can fall below 50%. Your exact 43.95% threshold was obtained through population-level optimization across the validation dataset.

# 8. What were the actual results of your optimized policy?

I retrieved these figures directly from your saved policy file.

### Validation results

|Metric|Actual result|
|---|--:|
|Total transactions|83,654|
|Approved|95.79%|
|Manually reviewed|2.21%|
|Declined|2.00%|
|Total estimated operational cost|$240,132.80|
|Estimated cost reduction compared with approving everything|**53.90%**|

### Financial cost breakdown

|Component|Estimated cost|
|---|--:|
|Approved fraudulent transactions|$195,544.07|
|Fraud missed during manual review|$5,445.49|
|Manual investigation expenses|$12,943.00|
|Incorrectly declined legitimate transactions|$26,200.24|
|**Total**|**$240,132.80**|

These are simulated economic results under the configured assumptions. They should not be presented as actual money saved by a financial institution.

# 9. How does this relate to your next phase?

This is precisely why we planned **Phase 8.5.7 — Interactive Policy Simulation**.

Your reviewers will be able to experiment with questions such as:

- What happens if we decrease the review threshold to 5%?
- What happens if we increase the decline threshold to 70%?
- What happens if we hire more fraud analysts?
- What happens if manual investigation becomes more expensive?
- What happens if the company prioritizes customer experience over fraud prevention?

The trained model can remain unchanged while the business decision policy changes.

For your current demonstration transaction, whose fraud probability is 37.86%:

|Review threshold|Decline threshold|Result|
|--:|--:|---|
|14.72%|43.95%|🟡 REVIEW|
|40%|60%|🟢 APPROVE|
|10%|30%|🔴 DECLINE|
|20%|50%|🟡 REVIEW|

The same transaction and same machine learning prediction can produce three different operational decisions.

That is one of the strongest differentiating aspects of RiskStream.

# 10. What should you tell your reviewers?

If a reviewer asks, **“Why did you choose 14.72% and 43.95% as your thresholds?”**, you can confidently answer:

> We implemented cost-sensitive decision threshold optimization. The model generates calibrated fraud probabilities, and a separate decision policy converts those probabilities into approval, review or decline actions.
> 
> We evaluated candidate threshold combinations on 83,654 validation transactions using a financial cost matrix that accounts for fraud losses, false declines, manual investigation expenses and limited analyst capacity.
> 
> The optimization selected 14.72% as the review threshold and 43.95% as the decline threshold because this combination minimized the estimated operational cost among the evaluated feasible alternatives while respecting our review capacity constraint.

## Where this is implemented in your project

|File|Purpose|
|---|---|
|[Saved IEEE-CIS policy](C:/Users/Kaushik/Desktop/RiskStream/models/policies/20261124083727-ieee_cis-lightgbm_no_behavior/policy-ieee-1.1.0-20261206070229.json)|Actual thresholds, cost assumptions and measured results|
|[evaluation.py](C:/Users/Kaushik/Desktop/RiskStream/src/riskstream/models/evaluation.py)|Mathematical threshold optimization|
|[policy.py](C:/Users/Kaushik/Desktop/RiskStream/src/riskstream/training/policy.py)|Policy tuning and evaluation|
|[decision_policy.py](C:/Users/Kaushik/Desktop/RiskStream/src/riskstream/inference/decision_policy.py)|Real-time decision execution|
|[calibration.py](C:/Users/Kaushik/Desktop/RiskStream/src/riskstream/models/calibration.py)|Fraud probability calibration|

**The central idea of your project is that predicting fraud and deciding what to do about potential fraud are two separate engineering problems.** RiskStream addresses both.