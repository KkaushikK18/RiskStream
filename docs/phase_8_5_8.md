# Phase 8.5.8 · Investigation and case management

## Present the workflow

Run these commands from the project root with the virtual environment active
and the existing local PostgreSQL, Redis and Redpanda services running.
Stop any older console launcher before launching a new one.

```powershell
python -m riskstream.cli db-upgrade
python -m scripts.run_console --owner demo --analyst demo-analyst
```

Open [the local console](http://127.0.0.1:8000/console). Pair with the
single-use launcher code. Sessions established before migration 0009 retain
read access. For a fresh analyst session, sign out and issue a new code.

```powershell
python -m riskstream.cli console-pair --owner demo --analyst demo-analyst
```

1. Select the completed validation scenario with 1,024 payments or replay
   validation from offset 0 with count 1024. The original policy sent 24
   payments for manual review.
2. Expand **Investigation queue** with **View cases**. Select **ieee_3405305**.
   Its score rounds to 37.86%. It falls between the original review and
   decline cutoffs. This opens the Investigation tab directly.
3. Choose **Lifecycle** to verify the recorded decision, then **Explain
   decision** to inspect model evidence. Use **Policy lab** to raise the
   review cutoff to 40%. This payment would be approved under that proposal.
   Return to **Investigation**. The original REVIEW remains in the queue.
4. Enter a reason such as “Checking why this payment falls in the review
   band.” Choose **Assign to me** and **Save action**. Add a note describing
   a specific risk driver visible in Explain decision. Omit personal data.
5. Choose **Resolve case**, select a finding and supply a reason. For example,
   select **Inconclusive** if the model evidence alone cannot establish fraud.
   Show the new revision in **Audit history** and the resolved queue filter.
6. Open the case again. Use **Reopen and assign to me** and record why another
   review is needed. The earlier resolution stays in the history. **Release
   assignment** returns the case to the open queue for another analyst.

## Scope and persistence

The queue joins console membership to committed IEEE-CIS scores. Each original
REVIEW starts open at revision zero. No backfill or background case writer is
needed. A scenario and transaction ID together identify a case. PaySim,
uncommitted payments and simulated policy changes create no cases.
The table sorts by descending risk with a stable score ID tie break. It pages
25 rows at a time across the whole scenario. Refresh the queue after changes
in other sessions. The live feed announces new reviews.

Migration 0009 adds a nullable analyst ID to console sessions and creates
case_events. The API only appends events. It does not provide edit or delete
operations. Each revision records the actor, time, action, reason, resulting
assignment and optional finding. Timestamps are stored in UTC and displayed
in browser local time. These records do not train the model, move the clock,
modify delayed outcomes, execute payments or rewrite the scoring journal.

## Permissions and API

The trusted local pairing command chooses the analyst ID. Use distinct IDs for
different people. The demo launcher combines presenter and analyst access.
A plain presenter or viewer can inspect cases in their workspace. Only a named
analyst can claim or reopen a case. Only its assignee can add notes, release
or resolve it. This is a rehearsal identity system, without external identity
verification or administrator reassignment.

Under `/v1/console/scenarios/{scenario}/cases` the GET collection accepts
`status` (all, open, assigned or resolved) and `offset`. GET on `/{tid}`
returns the case and history. POST on `/{tid}` requires the browser session,
same origin, CSRF token and the observed revision. For example,

```json
{"revision": 2, "action": "resolve", "resolution": "inconclusive", "note": "Evidence insufficient to verify fraud."}
```

Actions are claim, note, release, resolve and reopen. Reasons are required
and limited to 1,000 characters. Only resolve accepts a finding (fraud,
legitimate or inconclusive). A composite primary key prevents two concurrent
writers from committing the same revision. On HTTP 409 or a lost response,
refresh the case and inspect the history before trying again.

## Verification

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest -q tests/api tests/storage tests/streaming
python -m ruff check src scripts tests
```

The console validation uses a disposable PostgreSQL database and isolated
broker topics. It checks the queue against the 1,024-payment replay, applies
four revisions, rejects duplicate submissions and compares the original
overview and lifecycle before and after. JUnit reports are in
`reports/phase_8_5_8`. API tests also cover release and reassignment,
invalid transitions, workspace isolation, pagination and read-only access.
