# ADR 0013: Review queue capacity: headroom, a limit metric and an alert

Status: accepted (after Phase 6)

## Context

The decision policy chooses a REVIEW cutoff by minimizing cost within a review-queue limit
(`max_review_rate`, what the analysts can handle). The optimizer fills the queue right up to
that limit. For IEEE-CIS this produced a queue of 2.96% against a 3% limit on validation and
**3.73%** on test, 24% over: thresholds are fixed score cutoffs, and scores shift between
periods. Nothing in the live system would have noticed an equivalent overflow.

## Decisions

1. **Plan the queue below the limit.** The policy reserves `review_queue_headroom` of the limit,
   so thresholds are chosen for `limit x (1 - headroom)` (`planned_queue()` in
   `models/evaluation.py`). Default 0, so PaySim and the synthetic data are unchanged.
2. **Size the headroom from validation only.** `scripts/review_queue_analysis.py` measures the
   daily review share at fixed thresholds on the 30 validation days: mean 2.99%, std 0.59% (twice
   the 0.32% of random sampling, because fraud is bursty), 95th-percentile day 1.318x the mean.
   1 - 1/1.318 = 24.1%, rounded up to 25%. The need for headroom came from seeing the test
   overflow; its size did not. The test split only appears in the report afterwards.
3. **Expose the limit as a metric.** The policy file's `max_review_rate` becomes
   `riskstream_review_queue_limit_ratio{policy_version}`. It is labelled so that a policy without
   a limit can remove the series: an unlabelled `prometheus_client` gauge cannot be unset, and a
   stale limit would make the alert compare against the wrong number (a test caught this).
4. **Alert on the 24-hour share.** `ReviewQueueOverCapacity` (warning): the share of REVIEW
   decisions over 24 h above the limit for 1 h, with at least 500 decisions in the window.
   - A 24-hour window because analysts work a daily queue, and an hourly share is noise at a few
     hundred payments an hour (3% of 135 payments is about 4 reviews).
   - The volume guard stops a handful of decisions from alerting.
   - No stated limit means no alert: it never compares to a made-up default (a test pins this).
   - Each condition has a promtool test that fails when that condition is removed (checked by
     mutating the rule: dropping the volume guard, `for: 1h`, a default limit, the 24 h window, or
     lowering the threshold are all caught).
5. **The Model Serving dashboard shows the share against the limit.**

## Rejected

- **Capacity-aware cutoffs now.** Automatically raising the cutoff to hold the queue means
  approving more fraud exactly when fraud is rising. That is a business trade-off needing the
  drift monitoring and a champion/challenger comparison to evaluate; it belongs to Phase 7.
- **Alerting without headroom.** A policy planned at 98.7% of its limit would alert from noise
  alone (daily std 0.59% against a 0.04% gap).
- **An hourly share**, **a fixed hourly count**: too noisy at this volume.

## Consequences

- IEEE-CIS test: queue 2.79% (limit 3%), against 3.73% without headroom. The price: 60.8% of fraud
  reviewed or declined instead of 63.0%, and a cost reduction of 46.0% instead of 50.0%. The cost
  matrix does not price an overfull queue, so the trade is not computed by the optimizer.
- The headroom covers day-to-day noise and a drift of about its own size: the validation-to-test
  rise was 1.26x and the headroom allows 1.33x. A larger shift fills the queue; the alert reports it.
- The live PaySim policy (limit 2%, validation review share 0.11%) sits far below its limit, so the
  alert is a safeguard there, not a prediction.
- A policy file written before this change has no limit; its alert stays silent until it is re-tuned.