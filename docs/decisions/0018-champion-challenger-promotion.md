# ADR 0018: Champion/challenger comparison and a promotion rule written first

Status: accepted (Phase 7, part 5)

## Context
Part 4 leaves a registered, unapproved challenger. Replacing a working model is only safe if the evidence and the bar
were fixed before anyone saw the numbers. Otherwise the threshold drifts toward whatever the new model achieved.
Three problems need answers: which data to compare on, how to tell a real gain from noise, and who may switch.

## Decisions
1. **The rule is `configs/promotion.yaml`, written before the first comparison.** Every evaluation stores the SHA-256 of
   the rule it used, so a rule changed later is visible in the record. Six gates, all must pass:
   (1) the challenger's total policy cost is at least 1% lower than the champion's; (2) the lower bound of the 95%
   paired day-block bootstrap interval of the cost difference is above zero (2,000 resamples, fixed seed);
   (3) the challenger's REVIEW share on the window is within its policy's queue limit; (4) its calibration error (ECE)
   is at most 0.01 and at most 0.002 worse than the champion's; (5) its PR-AUC is not more than 0.005 below the
   champion's; (6) it uses the same feature version. A tie fails: a model that is already working is not replaced by
   an equal one.
2. **One window, later than both tuning windows.** The comparison uses matured days after the later of the two
   validation windows (champion validation ended on day 150, the challenger's on day 151), so neither model was fitted
   or tuned on it. At least 14 days and 300 fraud cases, otherwise the comparison refuses to run. To make the days
   matured, the simulated clock is advanced (default: end of data plus the 30-day maturity). No new data appears;
   the old test window ages. This window is the original IEEE-CIS test split minus its first day. The champion's
   test split was read twice before (disclosed in ADR 0011), the challenger's never; neither model's tuning saw it.
3. **Each model decides with its own policy**, as it would be deployed. Cost uses the dataset truth, because two
   policies decline different payments and observed labels cannot compare them. That oracle exists only in a
   simulation; in production this comparison needs shadow mode (Phase 8).
4. **A paired day-block bootstrap**, not a per-payment one: payments within a day share traffic mix and attacks, so
   days are the unit that resamples. With 30 days the interval is wide; that is the honest size of the evidence.
5. **Every comparison is recorded** in `model_evaluations` (champion, challenger, window, passed, the full result as
   JSON) with an audit event, whether it passes or not.
6. **Promotion needs a person and a passed evaluation against the current champion.** `promote-model` refuses
   without `--approved-by`, refuses a failed or missing evaluation, and refuses an evaluation made against a
   different champion than the one now registered. It then moves the MLflow aliases (`champion` to the challenger,
   `previous-champion` to the old champion, `challenger` removed), writes an approved copy of the policy (the original
   stays `unapproved`), writes an audit event and a promotion record. It does not change what serving loads: activation
   is Phase 8, and the `model_deployments` table keeps recording only what an API instance actually loaded.
7. **A champion must be registered first** (`register-champion`), so the registry has a baseline to demote and a
   rollback target.

## Consequences
- With two near-identical models and a 30-day window, the expected outcome is "not better with confidence", so the
  challenger is rejected. That is the rule working, not a failure of the pipeline.
- The gain a challenger must show is small in relative terms (1%) but must also clear the noise (the bootstrap), so a
  real small gain needs more days than this dataset offers.
- The comparison says nothing about live behaviour: both models are scored offline on simulated, fully known labels.
- The PaySim model that serves live is not part of this flow; PaySim has no meaningful fraud to compare on.
