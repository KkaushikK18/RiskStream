# Phase 8.5.7 Interactive policy simulation

[View the Policy lab screenshot](console/policy-lab.png). The browser capture used a
temporary database with validation cohort scores from the real model and a selected
payment scored through HTTP. The integration suite independently runs the full broker replay.

## Capstone walkthrough

Start the [console launcher](phase_8_5_2.md) with the updated code. Pair as a presenter.
Open **Transaction simulator**, **Batch**, **Use demo cohort**, then **Start batch**.
For the reference results wait for 1,024 committed decisions. In Transaction activity
enter `ieee_3405305` and select **View lifecycle**, then **Policy lab**. Viewers can
experiment with the same saved data. There is no deployment action.

1. The original score is 37.86%. The policy reviews scores from about 14.72% and
   declines from about 43.95%. This payment goes to review. The cohort contains
   967 approvals, 24 reviews and 33 declines.
2. Choose **40%**. This payment is now approved. All 24 original reviews become
   approvals for this particular cohort. The stored prediction and action remain visible.
3. Choose **10%**. The payment still goes to review, but 28 other approvals move
   to review. The resulting 52 reviews exceed the 30 whole slots by 22. The configured
   3% capacity is a share of payments. The review cutoff is an individual risk score.
4. In **Analyst capacity and review cost**, try five analysts and apply the staffing
   estimate. The capacity estimate uses eight hours per analyst, ten minutes per review
   and 3,245 payments per day. Changing capacity only changes feasibility. It does
   not automatically reroute excess reviews. Change the review fee to compare costs.
5. Choose **10% / 30%** to see the same payment decline. **Restore original** returns
   both cutoffs to their unrounded values and resets the operating assumptions.
   Open the transition table to see how many payments moved in each direction.

## Reproducible reference

These are the first 1,024 validation payments with the original decline cutoff held fixed.
The API takes fractions, while the browser uses percentages.

| Review cutoff | 5% | 10% | Original | 20% | 25% | 30% | 35% | 40% | 43% |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Reviews | 100 | 52 | 24 | 11 | 5 | 4 | 2 | 0 | 0 |

At the original 3% capacity, 25% headroom produces a planned share of 2.25%.
The baseline 24 reviews (2.34%) are above plan but within capacity. A tiny sample
can have zero whole slots. Use a representative batch to discuss staffing.

## What the projected costs mean

For each stored probability p and payment amount A, the current IEEE-CIS assumptions
in [thresholds_ieee_cis.yaml](../configs/thresholds_ieee_cis.yaml) give these expected costs in USD.

| Action | Estimated cost |
| --- | --- |
| Approve | p times (25 + A) |
| Review | review fee + 0.05 times the approval cost |
| Decline | (1 - p) times (20 + 0.33 times A) |

The configured review fee is $7. Costs use the same assumptions for both columns,
including any fee override. These are expectations based on calibrated scores.
No fraud labels, future outcomes or realized savings enter the estimate. At 10%,
the projected total falls from $2,616.72 to $2,207.99 only if all proposed reviews
can be handled at the assumed fee and effectiveness. The $408.73 difference excludes
any additional staffing overhead. It is not a recommendation to change the policy.

## API and safety

`GET /v1/console/scenarios/{scenario}/transactions/{tid}/policy-lab` is an authenticated,
workspace-scoped read. Optional parameters are `review`, `decline`, `capacity` (0 to 1),
`review_cost` (0 to 100,000 USD) and `cursor` (a positive checkpoint). Review must be
at or below decline. Equal cutoffs disable the review band. Equality at the decline
cutoff always declines. Omitted cutoffs use the original full-precision values.

The first response fixes the scenario journal cursor. Each comparison includes
only payments with a decision commit through that cursor, even if later payments
arrive. Partial cohorts are marked. **Refresh cohort** takes a new snapshot and
resets the controls. Missing scores, incomplete history, mixed model or policy
identities, amount-aware decisions and inconsistent original actions prevent a
misleading comparison. The capacity defaults to the stored review limit, with
an explicit fallback to the configured IEEE limit when absent. Costs and headroom
use the current project assumptions. The lab never modifies the scoring service,
deployments, stored scores, labels or scenario clock. PaySim remains separate.

## Verification

Run from the project root with the virtual environment active.

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming
python -m ruff check src scripts tests
```

The console suite creates a disposable PostgreSQL database and uses isolated local
broker topics. It exercises the nine reference cutoffs, checkpoint consistency,
threshold equality, costs, access scope, invalid policies, retry stability and clock
preservation. JUnit results are under `reports/phase_8_5_7`. The manual browser
check is the walkthrough above plus entering a review cutoff above decline and
checking that the previous result is hidden until the thresholds are valid again.
