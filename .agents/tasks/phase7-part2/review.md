# Review: Phase 7 part 2 and no-AWS docs
Verdict: APPROVED. No blockers.

Evidence
- Matured-ness: `performance.py` `mark_maturity` uses `event_time + maturity <= as_of`. A fraud label counts as known only when `label_time <= as_of`. `available_at` is not read (the module docstring says so, and `performance_sources.py` reads `label_time` only).
- Tests: `test_unmatured_payment_is_excluded_from_every_count_and_metric`, `test_label_time_not_available_at_decides_whether_a_label_is_known`, the bias oracle, weekly bucketing and empty/all-unmatured cases are present. The record shows 20 + 7 + 22 passed, and 334 passed / 22 skipped for the full suite with services stopped. The record says the full run with services did not complete and must not be read as a pass.
- Quoted numbers: the Phases.md and notes.md figures match `logs/phase7_part2_results.md` and the generated reports in `reports/performance`. Checked: 87,549 matured, 85,430 excluded, recall 31.1% vs 16.6%, cost 2.590 vs 2.905, review share 2.51%, the 240 h test-week precisions 18.2/18.6/22.4%, and the validation range 23-33%.
- Part A: Phase 10 and 11 rewording, the demo options with honest limits (no managed-cloud proof, laptop-only 5.9 GB numbers), and notes entry 13 are present. No claim of an AWS run.
- No alert was added, so no promtool case is needed. The reason is documented. The Docker-dependent checks (promtool, check_dashboards against live Prometheus) and the PaySim run are disclosed as not run. The IDLE handling for batch targets in `check_dashboards.py` is small and explained.
- The test split was scored for reporting only. The record and notes say no constant was changed afterwards.
- ADR 0015 added, Phases.md and notes entry 14 updated, no new packages, no commit.

Non-blocking: promtool and live dashboard checks remain unrun because Docker is down. The coder disclosed this.
