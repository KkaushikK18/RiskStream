# ADR 0015: Performance on matured labels, observed versus oracle

Status: accepted (Phase 7, part 2)

## Context
Part 1 produces delayed, selectively observed labels. Part 2 turns them into precision, recall and expected cost per
scoring week. Two things make a naive calculation wrong. A payment scored yesterday has no fraud label yet, so
counting it as legitimate flatters recent weeks. And declined payments are never labelled, so recall measured from
labels leaves out the fraud the system stopped.

## Decisions
1. **Matured payment:** `event_time + maturity <= as_of`. The default maturity is the dataset's longest chargeback
   delay from `configs/labels.yaml` (IEEE-CIS 720 h, PaySim 72 h). After that point every label the payment will ever
   get has a `label_time <= as_of`, which is the only reason "no label" may be read as "legitimate". `--maturity-hours`
   overrides it so the late-label bias can be shown. Payments inside the window are excluded from every performance
   number, even when an early label has already arrived. The boundary is inclusive.
2. **A label is known** only if `label_time <= as_of`. `available_at` is never read: in a simulation that replays weeks
   in minutes it is the wall-clock receipt time and means nothing.
3. **Observed view** (what the system can see): matured APPROVE and REVIEW payments, positive = a known fraud label.
   REVIEW precision = fraud among REVIEW / REVIEW. Recall = REVIEW fraud / (REVIEW fraud + APPROVE fraud), because
   declined fraud is invisible. Cost uses the same terms as `models.evaluation.policy_cost`; the cost of wrongly
   declined legitimate payments cannot be observed and is reported as null.
4. **Oracle view** (dataset truth `is_fraud`, all matured payments including DECLINE): REVIEW precision, precision and
   recall of REVIEW + DECLINE, recall of REVIEW alone (the like-for-like partner of the observed recall), and the full
   cost. `bias = oracle - observed` per metric. It exists only in a simulation; in production only the observed view
   exists, which is the point of showing both.
5. **Calibration:** Brier, ECE and quantile bins from `calibration_metrics` on all matured payments, and a weekly gap
   (mean predicted minus observed rate). Weekly bins would be too small, so weeks carry only the gap. Both views are
   reported, because the observed one leaves out the high scores that were declined.
6. **Review share** = REVIEW / all payments of the week, matured or not, because decisions are known at once. It is
   compared with the policy's `max_review_rate`.
7. **Weekly bucket** = `floor((event_time - epoch) / 7 days)` with the simulation epoch. A week with fewer than 200
   matured payments (`MIN_MATURED_PAYMENTS`) reports counts only. The constant was fixed before any run and was not
   changed after seeing numbers.
8. **No Prometheus alert.** The gauges come from an on-demand host command, so a stale value, not the model, would
   drive any alert, and an alert must be tested with promtool, which needs Docker. `ReviewQueueOverCapacity` already
   covers the live queue share.
9. **Gauges follow the `--metrics-port` pattern** of the stream workers. The new scrape job `performance-monitor` has a
   new `tier: batch`, so `ServiceDown` (tier app) and `InfraExporterDown` (tier infra) cannot fire when the command is
   not running. `scripts/check_dashboards.py` prints a down batch target as `IDLE` instead of counting a failure.
   Prometheus in a container reaches a host process only if it listens on `0.0.0.0` (`METRICS_HOST=0.0.0.0`).
10. **Data discipline.** The IEEE-CIS test split is scored only to report. The validation weeks are the period the
    thresholds were tuned on, so their numbers are optimistic; the report marks each week's period.

## Consequences
- Every number comes from simulated labels. The report demonstrates the mechanism and the size of the selection bias;
  it says nothing about real-world fraud performance.
- With the default 720 h maturity, the last 30 days of a dataset are excluded, so the newest weeks cannot be judged.
  That is the rule working. A shorter maturity includes them but lets late chargebacks leak in as bias.
- PaySim has almost no fraud labels (the live model declined every fraud payment), so meaningful runs use IEEE-CIS.
- Observed REVIEW precision equals the oracle's once matured, because analysts label REVIEW payments in both
  directions. The whole precision bias would come from late labels; the recall and cost bias come from DECLINE.
