# Implementation Plan: Phase 7 part 2, real performance tracking on matured labels

Decision: this does not split into separable features (core, CLI, gauges and dashboard all feed one report, and the docs need its measured numbers), so this is one plan for the existing implement-and-review loop.

## Design decisions (fixed before any run; the ADR in item 9 records them)

1. **Matured payment** = `event_time + maturity <= as_of`. Default `maturity` is the dataset's maximum chargeback delay from `LabelConfig` (IEEE-CIS 720 h, PaySim 72 h). Past that point every label that will ever exist has a `label_time <= as_of`, which is the only reason "no label" can be read as "legitimate". `--maturity-hours` overrides it, so the late-label bias can be shown.
2. **A label is known** only if `label_time <= as_of`. `available_at` is never read. A payment inside the maturity window is excluded from every performance number, even if an early chargeback for it has already arrived.
3. **Observed view** (what the system can see): matured payments with decision APPROVE or REVIEW. DECLINE is never labelled, so it is excluded. Positive = a known fraud label.
   - Observed precision = fraud among REVIEW / REVIEW.
   - Observed recall = REVIEW fraud / (REVIEW fraud + APPROVE fraud).
   - Observed cost = the same cost formula as `models.evaluation.policy_cost`, with `false_decline_cost` unobservable (reported as null).
4. **Oracle view** (dataset truth `is_fraud`, all matured payments, including DECLINE): precision of REVIEW, precision of flagged (REVIEW + DECLINE), recall of flagged, full expected cost. `bias = oracle - observed` is reported per metric. In the simulation the labels on APPROVE and REVIEW payments equal the truth once matured, so the whole bias comes from the missing DECLINEs. Under a short `--maturity-hours` it also contains late chargebacks.
5. **Calibration**: reuse `calibration_metrics` (Brier, ECE, quantile bins) for pooled matured payments. Weekly rows carry only mean predicted, observed rate and gap, because weekly bins are too small. Both views are computed, and the observed one is biased low because high scores are declined.
6. **Review share** = REVIEW / all payments in the week, matured or not, because decisions are known immediately. Compared with the policy's `max_review_rate`.
7. **Weekly bucket** = `floor((event_time - epoch) / 7 days)`, with `epoch` = `AppConfig.simulation_epoch`. Week 0 starts at the epoch. IEEE-CIS `event_time = epoch + (event_time_s - 86400) s`, so day 0 is the epoch. A week with fewer than `MIN_MATURED_PAYMENTS = 200` matured payments reports counts only, with null metrics. This constant is fixed now and not tuned afterwards.
8. **No alert.** The gauges come from an intermittent host batch job, so a stale value would drive any alert, and promtool needs Docker (the daemon is down right now: `docker ps` failed). `ReviewQueueOverCapacity` already covers live queue share.
9. **Prometheus gauges** follow the `--metrics-port` pattern of the stream workers (`prometheus_client.start_http_server`, `settings.metrics_host`). A new scrape job `performance-monitor` (`host.docker.internal:9104`) gets a **new `tier: batch`**, so `ServiceDown` (tier=app) and `InfraExporterDown` (tier=infra) cannot fire when the job is not running. `scripts/check_dashboards.py` must stop counting a DOWN batch target as a failure. For Prometheus in a container to reach the host process, `METRICS_HOST=0.0.0.0` is needed. The docs must state this.
10. **Data discipline.** The IEEE-CIS test split is scored only to report, and no threshold, constant or design choice is changed after seeing its numbers. Val (days 121-150) is the period the policy thresholds were tuned on, so its numbers are optimistic. The report marks each week's period (`val`/`test`). The numbers must be described as a demonstration of the mechanism on simulated labels, not as production performance.
11. **No new package** (polars, numpy, scipy, scikit-learn and prometheus-client are already in `requirements.txt`). Nothing is installed.

## Environment notes for the coder

- PowerShell output is often swallowed. Redirect to `logs\` and read the file. Example: `.\venv\Scripts\python.exe -m pytest <path> -q -p no:cacheprovider *> logs\perf_tests.txt; Get-Content logs\perf_tests.txt -Tail 30`
- The Docker daemon was unreachable at planning time (free RAM 1177 MB). Do not start Docker or any container, and do not touch `faultscope-*`. If it is reachable when you get there, still do not start Prometheus or Grafana without asking.
- Do not `git commit`. Do not start Phase 7 part 3.

# Implementation Plan

- [ ] 1. Write the pure analytics module `src/riskstream/monitoring/performance.py`.
      Input is one DataFrame (`transaction_id`, `event_time` UTC us, `decision`, `probability`, `amount`, `is_fraud` (truth, nullable), `label_is_fraud` (nullable), `label_time` (nullable), optional `period`). Provide:
      - `validate_frame` (raises `ValueError` on missing columns, unknown decision, probability null or outside [0,1], duplicate ids).
      - `mark_maturity(frame, as_of, maturity)`, `week_index(event_time, epoch)`.
      - `decision_cost(decision, y, amount, cm)`, which uses `CostMatrix.fraud_loss`/`false_decline_loss`, mirrors `policy_cost` and takes decisions, not thresholds.
      - `weekly_report(frame, *, epoch, as_of, maturity, cost_matrix, review_limit, min_matured=200, n_bins=10)` returning `{meta, weeks[], overall}`. Each week has counts (`payments`, `matured`, `unmatured_excluded`, `observed_payments`, `known_fraud`), `observed` and `oracle` blocks, `bias`, `calibration`, `review_share`, `review_limit`, `over_limit`, and `periods`.
      - `render_markdown(report)`, with the plain caveats (simulated labels, val is the tuning period, PaySim has almost no fraud labels).
      Reuse `calibration_metrics` from `riskstream.models.evaluation`. `review_limit=None` gives `over_limit=None`. Empty or all-unmatured input returns a valid report with null metrics, not an exception. Zero denominators give `None`.
      Files: src/riskstream/monitoring/performance.py
      Verify: covered by item 2 (`tests/unit/test_performance.py`).

- [ ] 2. Unit tests `tests/unit/test_performance.py` (pure frames, no I/O), following the helpers in `tests/unit/test_label_process.py`. Write them with the module, since the required tests live here. They must be able to fail (no `or True`):
      - **Unmatured excluded (required)**: a payment inside the maturity window, with an already-known early fraud label, appears in no count or metric. The boundary `event_time + maturity == as_of` is included. Changing `as_of` moves a payment from excluded to included.
      - **`label_time`, not `available_at`**: a matured payment whose `label_time > as_of` (use a short `maturity` override) is not counted as known fraud, so observed recall falls below the oracle.
      - **Bias oracle** on a hand-counted frame with all six reason cells (approve fraud/legit, review fraud/legit, decline fraud/legit): exact expected observed and oracle precision, recall and bias, declines absent from observed, and `oracle_cost - observed_cost == false-decline cost`.
      - **Cost cross-check**: `decision_cost` equals `policy_cost` (from `riskstream.models.evaluation`) for the same decisions.
      - **Weekly bucketing**: `epoch + 7d - 1us` and `epoch + 7d` fall in weeks 0 and 1. A week gap produces no row. The first week can be partial. Weekly counts sum to the overall counts.
      - **Review share** uses all payments including unmatured, with `over_limit` true, false and None (no limit).
      - **Calibration**: a constructed calibrated sample has a small gap, and the observed view excludes declines.
      - **Empty and edge cases**: empty frame, all unmatured, no fraud (recall None), no REVIEW (precision None), a week under `min_matured` (null metrics, counts kept), a single week, an unknown decision, a probability outside [0,1], a missing column.
      - **End to end with the real label process**: `plan_labels` on a seeded frame, then `weekly_report` at a late `as_of`. Observed REVIEW precision equals oracle REVIEW precision, and recall differs only through declines.
      Files: tests/unit/test_performance.py
      Verify: `.\venv\Scripts\python.exe -m pytest tests\unit\test_performance.py -q -p no:cacheprovider *> logs\perf_tests.txt` then read the file. All pass. Then `.\venv\Scripts\python.exe -m ruff check src tests scripts` is clean.

- [ ] 3. Data sources `src/riskstream/monitoring/performance_sources.py` (depends on 1).
      - `ieee_cis_frame(bundle_dir, policy_path, splits, epoch)`. Follow `run_policy_tuning` in `training/policy.py`: `registry_for("ieee_cis")`, `load_bundle(dir, registry.schema_hash(bundle.metadata["feature_set"]))`. For each split in turn, `load_features("ieee_cis", split)`, `bundle.predict_proba` on `df.select(bundle.feature_names)` as float32, free the features, keep only meta columns plus probability. Decisions come from the policy file thresholds through `DecisionPolicy.load(...).decide` (vectorize with `DecisionThresholds` or `np.where`, and assert it matches `decide` in a test). `event_time = epoch + (event_time_s - 86400) s`. Labels come from `plan_labels(payments, LabelConfig.load("ieee_cis"))`. `period` = split name. Process splits sequentially to stay under about 1 GB, and log `peak_rss_mb()` from `monitoring/resources.py`.
      - `live_frame(session, dataset, truth)` for the deployed system: champion `PredictionRow` joined to `TransactionRow` and a LEFT JOIN to `LabelRow` (`label_is_fraud=LabelRow.is_fraud`, `label_time=LabelRow.label_time`, converted with `utc()`). `amount` is converted from Decimal to float. Truth comes from `attach_truth` (as in `labels/sender.py`), and payments without truth keep a null `is_fraud` and are excluded from the oracle only, with the count reported.
      - `default_bundle(dataset)` and `default_policy(bundle_dir, dataset)` (newest `*-<dataset>-*` candidate, as `cmd_tune_policy` does; newest `policy-<thresholds_config(dataset)["policy_version"]>-*.json`).
      Files: src/riskstream/monitoring/performance_sources.py, tests/unit/test_performance_sources.py (IEEE time mapping at day 0 and day 181, decision vectorization equals `DecisionPolicy.decide`, `default_policy` choice on a temp directory), tests/api/test_performance_live.py (reuse the `sc` fixture and helpers of `tests/api/test_label_sender.py`: score payments, deliver labels with `sender.run`, read with `live_frame`. Assert a label is known only by its `label_time`, even though its `available_at` is already in the past, and that a payment with no label has null label columns. Assert unmatured payments are excluded end to end.)
      Verify: `pytest tests\unit\test_performance_sources.py tests\api\test_performance_live.py -q -p no:cacheprovider *> logs\perf_src.txt`. The API tests need the live Postgres. If it is unreachable they skip the way the existing API tests do. State that in the final report rather than claiming they ran.

- [ ] 4. CLI command `monitor-performance` in `src/riskstream/cli.py` (depends on 1 and 3).
      Add `cmd_monitor_performance` after `cmd_send_labels` and register the parser before `register_streaming(sub)`. Flags: `--dataset {ieee_cis,paysim}`, `--bundle`, `--policy`, `--splits` (ieee_cis, default `val test`), `--as-of-step` (paysim live), `--maturity-hours`, `--min-matured`, `--metrics-port`.
      - ieee_cis: offline source. `as_of` defaults to the latest scored `event_time`.
      - paysim: live DB source (`DATABASE_URL`, `settings.policy_path`, `AppConfig.simulation_epoch`; `as_of_time(epoch, latest step)`).
      Write `reports/performance/<dataset>-<model_version>-<policy_version>.json` and `.md`, print the overall summary, and exit 0.
      With `--metrics-port`, call `performance_metrics.publish(report)` (item 5) and then keep serving until interrupted.
      Lazy imports as in the other commands.
      Files: src/riskstream/cli.py (a parser test is added to tests/unit/test_performance_sources.py, using `build_parser().parse_args`)
      Verify: `.\venv\Scripts\python.exe -m riskstream.cli monitor-performance --help *> logs\help.txt`; parser test passes.

- [ ] 5. Gauges `src/riskstream/monitoring/performance_metrics.py` (depends on 1).
      Define gauges (all `riskstream_perf_*`, each with `dataset` and `week_start`; precision, recall, cost and calibration gap also with `view` = observed|oracle): `riskstream_perf_precision`, `riskstream_perf_recall`, `riskstream_perf_cost_per_payment`, `riskstream_perf_calibration_gap`, `riskstream_perf_review_share`, `riskstream_perf_matured_payments`, plus `riskstream_perf_review_queue_limit{dataset}` and `riskstream_perf_last_run_timestamp_seconds{dataset}`. `publish(report)` first `.clear()`s every gauge, as `_set_review_queue_limit` does in `api/main.py`, so a smaller report leaves no stale weeks. It skips `None` values. Week labels are ISO dates (about 27 values on IEEE-CIS, so cardinality is bounded).
      Files: src/riskstream/monitoring/performance_metrics.py, tests added to tests/unit/test_performance.py (values via `REGISTRY.get_sample_value`; stale week removed on a second publish; None skipped).
      Verify: `pytest tests\unit\test_performance.py -q`.

- [ ] 6. Dashboard panels, scrape job and check script (depends on 5).
      - `scripts/build_dashboards.py`: add an optional `transformations` argument to `Board.panel` (omitted = no key, so the other boards are unchanged). In `model_board()`, add a row "Labelled performance (matured payments only)" with a text panel (simulated labels, matured only, offline batch), a stat "Last performance run" (`max(riskstream_perf_last_run_timestamp_seconds) * 1000`, unit `dateTimeAsIso`, `no_value="never run"`), and a table "Performance by scoring week". The table has instant targets A..F on the gauges (`max by (dataset, week_start, view) (...)`) and `merge` plus `organize` transformations that rename `Value #A..` to metric names and hide `Time`. Update the board description and the old text panel that says labelled performance "arrives in Phase 7". Do not use `histogram_quantile` and do not use `or vector(0)`. Do not use the bare word `time()` (the metric-name test would read it as unknown).
      - Run `.\venv\Scripts\python.exe scripts\build_dashboards.py` to regenerate `infrastructure/grafana/dashboards/riskstream-model-serving.json`.
      - `infrastructure/prometheus/prometheus.yml`: add job `performance-monitor`, target `host.docker.internal:9104`, `tier: batch`, with a comment that it is down whenever the host command is not running.
      - `tests/unit/test_observability_config.py`: add `import riskstream.monitoring.performance_metrics  # noqa: F401` next to the other metric imports, widen the tier assertion in `test_prometheus_config_loads_rules_and_scrapes_exporters` to `{"app", "infra", "batch"}`, and add a test that the new panels exist, are instant and reference only registered `riskstream_perf_*` metrics. The `len(uids) == 3` assertion stays true (no new board).
      - `scripts/check_dashboards.py`: in the scrape-target loop, a DOWN target whose `labels.tier == "batch"` is printed as `IDLE` and not counted as a failure.
      Files: scripts/build_dashboards.py, infrastructure/grafana/dashboards/riskstream-model-serving.json (generated), infrastructure/prometheus/prometheus.yml, scripts/check_dashboards.py, tests/unit/test_observability_config.py
      Verify: `.\venv\Scripts\python.exe scripts\build_dashboards.py --check` prints "dashboards up to date". `pytest tests\unit\test_observability_config.py -q` passes (the promtool test skips without Docker). Then `.\venv\Scripts\python.exe scripts\check_dashboards.py *> logs\check_dash.txt`. It needs Prometheus on :9090. If it is not reachable, record "not run: Prometheus not available" and do not claim it passed. Do not start containers unasked.

- [ ] 7. Real IEEE-CIS run (depends on 1 to 5; read-only apart from `reports/performance/`).
      `.\venv\Scripts\python.exe -m riskstream.cli monitor-performance --dataset ieee_cis --bundle models\candidates\20261124083727-ieee_cis-lightgbm_no_behavior --policy models\policies\20261124083727-ieee_cis-lightgbm_no_behavior\policy-ieee-1.1.0-20261206070229.json *> logs\perf_ieee.txt`
      Policy values read at planning time: review threshold 0.14721, decline 0.43955, `max_review_rate` 0.03. Read the JSON and markdown report. Record the real numbers: weekly matured counts, observed vs oracle precision, recall and cost, calibration gap, review share vs 3%, peak RSS and runtime. Expect the last weeks of the test split to be mostly unmatured at the default `as_of` (30-day maturity). That is the maturity rule working and must be reported as such, not worked around. Also run once with `--maturity-hours 240` and report how the late-label bias changes the observed numbers against the oracle. Do not change any constant after seeing results.
      PaySim: if Postgres is reachable, run `monitor-performance --dataset paysim` and report it. If not, do not run it, and cite the Phase 7 part 1 result (27,309 payments, 268 declined, 39 analyst labels, no chargebacks) with that provenance. Say plainly that PaySim has almost no fraud labels, because the live model declined every fraud payment.
      Files: reports/performance/* (generated, not committed)
      Verify: the command exits 0 and the report files exist. Spot-check one week by hand (recompute REVIEW precision from the counts in the JSON).

- [ ] 8. Full regression (depends on 1 to 6).
      `powershell -ExecutionPolicy Bypass -File logs\runtests.ps1` (writes `logs\pytest_full.txt`). Expected: the previous 327 tests plus the new ones pass, with no new failures. Then `.\venv\Scripts\python.exe -m ruff check src tests scripts` is clean. Compare skips with the baseline: the live-service tests run only if the services are up, so report the real pass/skip counts.
      Verify: `Get-Content logs\pytest_full.txt -Tail 15`.

- [ ] 9. Documentation (depends on 7 and 8, because it quotes measured numbers).
      - `docs/decisions/0015-performance-on-matured-labels.md`: the design decisions above (maturity rule, observed vs oracle definitions, cost observability, no alert and why, batch tier scrape, data discipline) and consequences (simulated labels; PaySim has almost no fraud labels; oracle exists only in simulation).
      - `Phases.md`: set the Phase 7 status line to "part 2 of 5 done", the Progress table row 2 to **Done**, add a "Part 2: real performance tracking (done)" subsection with the real results table and caveats, fix the step 3 example (`monitor-performance --dataset ieee_cis ...` with the real flags), update the test count, and mark the Prometheus alert as deliberately not added.
      - `notes.md`: entry `14` in the same format as entries 12 and 13 (Phase, Before, Change, Result, Finding, Limits, Files changed).
      - `docs/monitoring.md`: the new dashboard section, the `performance-monitor` job and `METRICS_HOST=0.0.0.0`, and how to run it. Remove "Data drift and labelled model performance are Phase 7" for the performance half only. `README.md`: add the command beside `send-labels` if it lists commands.
      Verify: `pytest tests\unit\test_observability_config.py -q` (dashboard docs unaffected); every number quoted in the docs appears in `reports/performance/*.json` or `logs\pytest_full.txt`.

## Digest

Verified at planning time: the files below were read. I ran no build or tests. The last full run reported by the task is 327 passed. `docker ps` failed (daemon not running). Free RAM was 1177 MB. Python venv is `venv\`. No new packages are needed.

| File | Block to change | Test that covers it |
|---|---|---|
| src/riskstream/monitoring/performance.py (new) | `weekly_report`, `mark_maturity`, `week_index`, `decision_cost`, `validate_frame`, `render_markdown`; reuses `labels.process.plan_labels`/`LabelConfig`, `models.evaluation.CostMatrix`/`calibration_metrics`/`policy_cost` | tests/unit/test_performance.py (new) |
| src/riskstream/monitoring/performance_sources.py (new) | `ieee_cis_frame`, `live_frame`, `default_bundle`, `default_policy`; patterns from `training/policy.py::run_policy_tuning`, `labels/sender.py::read_decisions` / `attach_truth` / `as_of_time` | tests/unit/test_performance_sources.py (new), tests/api/test_performance_live.py (new, needs Postgres) |
| src/riskstream/monitoring/performance_metrics.py (new) | gauges and `publish`; pattern `monitoring/metrics.py` and `_set_review_queue_limit` (`api/main.py` ~line 53) | tests/unit/test_performance.py |
| src/riskstream/cli.py | add `cmd_monitor_performance` after `cmd_send_labels` (~line 152); parser block after `sl.set_defaults(func=cmd_send_labels)`, before `register_streaming(sub)` | parser test in tests/unit/test_performance_sources.py |
| scripts/build_dashboards.py | `Board.panel(...)` gains `transformations`; `model_board()` description, text panel and new row | tests/unit/test_observability_config.py (`test_dashboards_match_generator` and the panel tests) |
| infrastructure/grafana/dashboards/riskstream-model-serving.json | generated by `scripts/build_dashboards.py` | same |
| infrastructure/prometheus/prometheus.yml | new job `performance-monitor`, `tier: batch` | `test_prometheus_config_loads_rules_and_scrapes_exporters` (tier set widened) |
| scripts/check_dashboards.py | scrape-target loop under `print("== scrape targets")` | manual run (needs Prometheus); not covered by pytest |
| tests/unit/test_observability_config.py | import near lines 21-22; tier assertion (~line 224); new panel test | itself |
| docs/decisions/0015-*.md, Phases.md (Phase 7 Status, Progress table, Part 2 subsection, step 3 example), notes.md (entry 14), docs/monitoring.md, README.md | documentation only | numbers cross-checked against reports and logs |

Existing behaviour to preserve: `test_dashboards_have_unique_uids_ids_and_prometheus_datasource` asserts exactly 3 boards (add panels to the model board, not a fourth board). `test_dashboard_queries_reference_known_metrics` requires every `riskstream_*` name in a query to be registered in `REGISTRY` (hence the import in the test). Stat and table panels need instant queries. Percent timeseries need `max=1`.

Baseline of passing tests today: 327 (per the task, with live services up). Not re-run in this planning step.
