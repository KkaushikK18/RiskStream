# ADR 0016: Drift monitoring with our own PSI/KS engine

Status: accepted (Phase 7, part 3)

## Context
Part 3 must say when recent traffic no longer looks like what the model learned from, and when the model's scores
have shifted, so the review queue and the policy thresholds may no longer fit. The earlier install check found that
Evidently 0.7.23 does not import on pandas 3.1.1 without a shim, and costs about 1 GB for 5,000 rows of 442 features.

## Decisions
1. **Own engine for numbers and alerts** (`monitoring/drift.py`): PSI per feature, KS statistic as a second opinion,
   PSI on the model score, decision mix change, fraud-rate change (two-proportion z). Seconds of runtime and about
   1.4 GB peak for 407 features (a 50,000-row reference and about 140,000 scored rows), no dependency on a patched
   third-party import.
2. **Rules fixed before the first real run:**
   - bins come from the reference: up to 10 quantile bins, or one bin per value when a column has at most 10 distinct
     values, plus a null bin and an "other" bin for values never seen in the reference; proportions floored at 1e-4;
   - a feature is **drifted** at PSI >= 0.25 and **moderate** from 0.10 (the usual industry bands). KS is reported,
     not used for the flag: with tens of thousands of rows its p-value is tiny for any difference;
   - a window with fewer than 500 rows is not evaluated; a window with fewer days than the window length (the end of
     the data) is marked partial, reported, and not exported, because it over-represents some weekdays;
   - alerts: `FeatureDriftWidespread` at >= 10% of features drifted, `ScoreDistributionDrift` at score PSI >= 0.25,
     each with `for: 5m` and silent when the last run is older than 8 days.
3. **Two references.** Features are compared with a seeded 50,000-row sample of the training split. The score and the
   decision mix are compared with a *baseline window* (the first 14 days after training), not with training scores,
   because a model scores data it was fitted on differently from new data and would flag every clean window.
4. **A control run is part of every report:** two random halves of the training sample must flag nothing.
5. **Gauges and alerts follow the part 2 pattern:** `drift-report --metrics-port 9105`, scrape job `drift-monitor`
   with `tier: batch`. Unlike part 2, alerts are added now because Docker is available for promtool tests and a
   freshness guard answers the stale-gauge objection.
6. **Evidently HTML report: not built in this part.** Our report is Markdown and JSON. A cross-check against Evidently
   and an HTML report behind a compatibility shim remain optional and would not change any number or alert.
   Pinning pandas below 3 stays rejected.

## Consequences
- PSI is sensitive to a change in how often a field is missing. On IEEE-CIS the `V` and `M` columns show high PSI with
  tiny KS in the last windows, which is a missing-value change, not a shift of values. The runbook says so.
- Time-linked features (day of week, elapsed-time counters) drift by construction.
- A 1 SD shift injected into continuous columns is not always visible: on skewed columns the standard deviation is
  dominated by outliers and the bulk barely moves. The engine found 34 of 60 such injections (see `Phases.md`).
- The fraud-rate check uses dataset truth in the simulation; in production it must use matured labels.
