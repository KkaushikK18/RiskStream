# ADR 0017: Retraining as a host-run Prefect flow on a matured window

Status: accepted (Phase 7, part 4)

## Context
Parts 2 and 3 say when a model is going stale. Part 4 produces a replacement candidate (a *challenger*) in one
repeatable command, without touching the model that is serving. Three things can go wrong in a naive retrain: it can
learn from payments whose labels have not arrived yet (so it learns that recent fraud is legitimate), it can reuse the
original test split and spoil it, and it can overwrite or be mistaken for the champion.

## Decisions
1. **Prefect, no server, on the host.** The flow runs in Prefect's ephemeral mode (`run-flow retrain`), with state
   under `logs/prefect_home`. A server container was rejected earlier: it would be down whenever Docker is stopped for
   training, which this laptop needs. Tasks give a named step, a retry policy and a record of each step; nothing else
   about Prefect is used.
2. **Matured window only** (`configs/retrain.yaml`, fixed before the first real run). At simulated time `as_of_day`,
   day `d` is matured when `d + 1 + maturity_days <= as_of_day`, with `maturity_days` the longest chargeback delay
   (30 for IEEE-CIS). The newest 30 matured days are the challenger's validation window (calibration, thresholds,
   selection); every earlier day is the fitting window, with all fraud and the same deterministic 25% negative sample as
   the original training. A check fails the run if any row after the cutoff was read, or if either window has too few
   fraud cases (fit 1,000, validation 300).
3. **The original test split is not read.** The challenger's validation numbers are optimistic (they select and tune).
   The honest comparison with the champion is part 5, on a window neither has been tuned on.
4. **Features and encoders are reused, not refitted.** Features come from the existing point-in-time tables of the
   current feature version. Refitting encoders or the V-column selection is a new feature version, not a retrain.
5. **Labels are the dataset's truth for matured payments.** A production retrain would see only the labels the system
   observed (declined payments are never labelled), which part 2 measures as a bias of 14.5 recall points. Training on
   observed labels is a known feedback-loop problem and is left open on purpose, not hidden.
6. **Same model as the champion** (`model_name` from its bundle metadata), tuned with the model's configured trials.
   Choosing a different model family is a modelling experiment, not a retrain.
7. **Challengers live in `models/challengers/`**, never `models/candidates/`, because `default_bundle` and `tune-policy`
   pick "the newest candidate" and would otherwise pick a challenger without anyone deciding to.
8. **A challenger gets its own policy**, tuned on its validation window with the same cost configuration and queue
   limit, written with `"test": null` and status `unapproved`. Serving is never changed by this flow.
9. **MLflow registry.** Each run registers a new version of `riskstream-<dataset>` whose source is the run's bundle
   artifact directory (the bundle is not an MLflow model flavour) and moves the alias `challenger` to it. The alias
   `champion` is set only by promotion in part 5.
10. **Retries only where they help:** the fit is deterministic and not retried; the policy step is retried once and the
    registration twice (disk and tracking store).

## Consequences
- With a 182-day dataset and a 30-day maturity, a retrain at the end of the data uses days 0-121 for fitting and
  122-151 for validation: nearly the same data as the champion (0-120, 121-150). The flow works, but the result is a
  near-twin of the champion, and the measured difference is mostly random-seed and window noise. A retrain that gives
  a materially different model needs more time than this dataset covers.
- `MLFLOW_TRACKING_URI` must be reachable. With the MLflow container stopped, pass `--mlflow-uri` with the local
  sqlite file.
- The flow needs about 1 GB beyond the Prefect temporary server; stop the Docker stack on a small machine.
- The temporary Prefect server logs a harmless "I/O operation on closed file" error when the process exits under a
  redirected stream.
