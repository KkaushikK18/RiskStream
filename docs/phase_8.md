# Phase 8 release and rollback runbook

## What is active

Migration 0007 adds rollout generation metadata to model_deployments. The original
PaySim startup record stays separate. Both datasets serve their configured baseline
unless an operator enables a rollout and the API has the matching local artifacts.
No champion alias is changed by these commands. The existing IEEE retrain failed
evaluation 1 and must stay out of canary traffic.

## Prepare a shadow

Run from the project root in the virtual environment. Start PostgreSQL, Redis and
Redpanda as in [local setup](local_environment.md). Apply migrations before starting
API replicas. Use trusted local bundles only. The loader deserializes joblib files.

The checked local MLflow metadata is in mlflow.db. The Docker registry was empty
during validation. This example selects the local registry explicitly for a host
process. Use identical environment settings in the API and operator terminals.

```powershell
python -m riskstream.cli db-upgrade
$env:MLFLOW_TRACKING_URI = "sqlite:///" + (Resolve-Path mlflow.db).Path.Replace("\","/")
$env:IEEE_FEATURES_PATH = "data/processed/ieee_cis/features/vieee-1.1.0"
$env:IEEE_MODEL_BUNDLE_PATH = "models/candidates/20261124083727-ieee_cis-lightgbm_no_behavior"
$env:IEEE_POLICY_PATH = "models/policies/20261124083727-ieee_cis-lightgbm_no_behavior/policy-ieee-1.1.0-20261206070229.json"
$env:ROLLOUT_CANDIDATES = '{"ieee_cis":{"registry":"riskstream-ieee_cis","alias":"challenger"}}'
python -m riskstream.cli serve
```

An alias resolves once on startup to a model_version tag or the final component
of the legacy bundle tag. The matching local directory must exist in models/challengers
or models/candidates. To pin a trusted artifact instead, supply bundle and policy
paths in the dataset entry. The policy defaults to the newest configured version.
Keep the API and operator on the same immutable files. Reload all API processes
when changing candidate settings. A container needs the same files mounted and
access to the chosen registry. A host SQLite path is not visible inside Compose.

In the operator terminal, use the actual operator identity. Release changes use
database credentials. There is no public HTTP mutation endpoint.

```powershell
python -m riskstream.cli deploy --dataset ieee_cis --mode shadow --actor $env:USERNAME
python -m riskstream.cli rollout-status --dataset ieee_cis
```

Score fresh IDs with the [replay workflow](streaming.md#ieee-cis-scenario-replay).
Check GET /v1/rollouts/ieee_cis with a reader key. Confirm candidate_loaded and
increasing paired attempts before evaluating a release. GET /v1/rollouts/paysim
has the same contract. Use ?generation=ID or CLI --generation ID for history.

The API reads the active generation when a candidate is configured. The shadow
receives the exact scored feature vector after commit in a bounded, single-worker
executor. A stalled prediction does not hold up the original response. PostgreSQL
lookup, enqueue and shared resource contention can still add overhead. Shadow
observations are best effort. A full queue, process exit or failed write can lose
an observation. Check observer failures and sample counts. No shadow emits a
payment event. PaySim saves a shadow prediction row. Both datasets save paired
scores, decisions and timings as rollout.sample.GENERATION audit events.

## Review evidence

Compare decision counts, agreement, score percentiles, candidate latency, review
share and mature_label_metrics. The latter include only released, mature labelled
payments. Precision and recall flag REVIEW or DECLINE. Costs use the release's
cost matrix and the same known subset for each side. A missing label is unknown.
Observed payments are selected by the original policy. These estimates cannot
replace Phase 7 evaluation on the complete historical outcome population.

The Model Serving Grafana dashboard has a Release safety row with traffic,
baseline and candidate decision rates, latency and failures. The traffic gauge
updates on requests. Inspect deployment history for the authoritative state.
[Incident procedures](incident_runbooks.md#rolloutreverted) cover both alerts.

## Canary and rollback

Only an approved, distinctly versioned policy with a named approver can move
past shadow. A different model also needs the latest passing evaluation against
the current baseline, matching policy thresholds and a recorded Phase 7 promotion.
After promotion select the approved policy and shadow that exact artifact again.
Registry promotion and routing are separate. The API baseline stays pinned for
rollback. The current training promotion workflow supports IEEE-CIS. PaySim can
shadow a compatible new model or canary an approved policy on identical model files.

For an eligible release, run one stage at a time with fresh payments in between.
The actor must check the evidence before every increase.

```powershell
python -m riskstream.cli deploy --dataset ieee_cis --mode canary --percent 1 --actor $env:USERNAME
python -m riskstream.cli rollout-status --dataset ieee_cis
python -m riskstream.cli rollback --dataset ieee_cis --actor $env:USERNAME
```

- Stages are shadow, 1%, 5%, 25%, 100%. Each advance requires 100 healthy
  paired observations in the preceding stage. Only selected payments count during
  canary. At 1%, plan for about 10,000 fresh IDs to collect 100 pairs.
- A SHA-256 bucket on the transaction ID (scenario-scoped for IEEE) determines
  selection. Existing requests return the original stored version, decision and role.
- A single candidate exception or inference over 100 ms reverts a canary. The last
  100 pairs also trigger rollback if candidate review share exceeds the tighter
  policy capacity (baseline default 2%) or two-sample score KS exceeds 0.20.
  The triggering payment uses the baseline. Queue and KS checks start at 100 pairs.
  These are local safety settings, not throughput guarantees. An inference timeout
  stops waiting for a result but does not terminate a native computation.
- PostgreSQL serializes changes with a dataset-specific advisory lock. Rollback
  writes a new generation and an audit entry. Verify baseline mode and a **new**
  payment. In-flight requests may already have committed. A 100% canary remains
  reversible. Rollback does not rewrite registry aliases, policy files or old payments.
- Inspect candidate loading failures before enabling any stage. An API lacking a
  candidate serves the baseline. Identical settings across replicas are essential.
  A loaded artifact fingerprint mismatch reverts the affected generation.

## Amount-aware policy rehearsal

Use a separate policy file for the same model with a distinct policy_version and
strategy set to amount_aware. Keep its threshold fields for schema compatibility.
The candidate chooses the least expensive of three actions using calibrated p
and the dataset cost matrix. Approve costs p times fraud loss. Review costs the
review fee plus residual expected fraud loss. Decline costs (1-p) times the cost
of a false decline. IEEE canary responses omit numeric cutoffs by returning null.
Use this policy only as a rollout candidate. The baseline loader uses thresholds.

Example for a PaySim shadow with the existing local model configured as baseline.

```powershell
$env:ROLLOUT_CANDIDATES = '{"paysim":{"policy":"configs/paysim_amount_shadow.json"}}'
python -m riskstream.cli deploy --dataset paysim --mode shadow --actor $env:USERNAME
```

Start the API with the same settings. This sample is intentionally unapproved.
Never change an approval merely to pass the gate. The IEEE rehearsal routed 10
of 100 validation payments to review, exceeding the 3% limit. Progression was
refused. A separate synthetic approval fixture verified successful canary routing.

## Reproduce tests

Run `python -m scripts.validate_lifecycle --release` to create an isolated database, run
both release suites, archive JUnit results and drop the database. The command expects
the Compose services, local registry and artifacts described above.

Run `python -m pytest tests/api/test_release.py -q` for the PaySim release gates,
all traffic stages, CLI, retries and automatic rollback. The opt-in integration
test in tests/integration/test_release.py requires a **disposable** PostgreSQL
database, the local registry and IEEE artifacts. It copies registry metadata
into a temporary SQLite database. Never supply the application database as
RISKSTREAM_TEST_DATABASE_URL. The fixture drops and recreates tables.
