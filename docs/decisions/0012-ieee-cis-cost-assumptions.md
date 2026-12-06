# ADR 0012: Cost assumptions for the IEEE-CIS decision policy

Status: accepted (after Phase 6)

## Context

The decision policy (APPROVE, REVIEW, DECLINE) minimizes expected cost on validation, so the
costs decide the thresholds. The first IEEE-CIS policy reused PaySim's costs, which were
chosen for simulated mobile money and have no basis for e-commerce card payments.

## Decisions

1. **Costs live in a per-dataset file** (`configs/thresholds_ieee_cis.yaml`) that replaces the
   same keys of `thresholds.yaml`, the way `model_<dataset>.yaml` already works. PaySim and the
   synthetic data keep their original costs (a test checks this).
2. **Perspective: an online merchant, card-not-present, in USD.** IEEE-CIS comes from a payment
   processor and the data does not say who bears the loss. A processor that guarantees payment
   would lose the full order value but earn only a fee on a declined sale, which is a different
   matrix. It is not modelled; the scenarios cover how much the numbers matter.
3. **Each number is sourced, derived, or assumed, and says which.** The kind and the source
   links are stored in the config, in every policy file, and in the policy report. A test fails
   if a cost has no basis, if a non-assumed cost cites no source, or if a derived number no
   longer follows from its inputs.
4. **Costs were fixed before looking at results.** The baseline was written from the sources, then
   evaluated. It was not adjusted to improve a metric. Uncertainty is shown by scenarios, which
   are re-optimized separately (thresholds are chosen again under each).
5. **Baseline values.**
   - Fraud approved: 1.0 x amount + 25 USD. LexisNexis' 4.61 USD per 1 USD of fraud is a
     scenario, not the baseline: it includes operating costs that one decision does not change.
     Counting only the goods' cost (0.67 x amount) is also a scenario.
   - Legitimate declined: 0.33 x amount + 20 USD. The margin is the retail average; the fixed part
     is expected lost future orders plus a support contact, and is the least certain number.
   - Review: 7 USD (10 minutes at 40 USD/h). Reviewers stop 95% of fraud: no published figure
     was found, so it is marked assumed and tested at 80%.
   - Review capacity: 3% of payments, from a two-analyst staffing calculation on the measured
     average of 3,245 payments per day. This turned out to be the assumption that matters most.
6. **The threshold search grid is 1,200 steps for IEEE-CIS** (300 for PaySim, unchanged). At 3.5%
   fraud, 300 steps are about 140 payments apart; a validation-only check showed 1,200 steps cost
   1.0% less and 4,800 only 0.2% less again with unstable thresholds.
7. **The policy stays `unapproved`.** These figures stand in for a merchant's finance and fraud
   operations teams, who own the real ones.

## Rejected

- Keeping PaySim's costs: no basis for e-commerce, and they produced a policy that declined 4.4%
  of payments, too many for costs where a false decline is cheaper than a missed fraud.
- Using LexisNexis' multiplier as the baseline: overstates the cost of one approved fraud.
- Choosing costs to maximize a metric: costs are inputs from the business, not tuning knobs.

## Consequences

- With these costs and a queue planned at the full limit (policy `ieee-1.0.0`), test results were:
  63.0% of fraud reviewed or declined, 50.0% cheaper than approving everything. The queue reached
  3.73% of payments against its 3% limit, which led to [ADR 0013](0013-review-queue-capacity.md):
  the current policy `ieee-1.1.0` plans the queue below the limit and the live system alerts on it.
- Existing bundle metadata and the training report keep the PaySim-cost thresholds; the policy
  file is the one used for decisions.