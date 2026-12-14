# Phase 8.5.14 | Console integration validation

## Reproduce

Use the project virtual environment, Node.js, the approved IEEE-CIS artifacts,
validation data and local PostgreSQL, Redis and Redpanda services. Install
the optional browser dependencies with `python -m pip install -e ".[browser]"`.
The default Windows test uses headless Microsoft Edge. For bundled Chromium
run `python -m playwright install chromium` and set
`RISKSTREAM_BROWSER_CHANNEL=chromium`.

```powershell
python -m scripts.validate_lifecycle --console
python -m pytest tests/api tests/storage tests/streaming tests/unit/test_drift.py -q
python -m ruff check src scripts tests
```

The console command runs the Node guide checks and creates a disposable
PostgreSQL database and isolated broker topics. A skipped pytest case or
missing browser evidence fails the command. It drops the database on exit.
The report directory contains a JUnit file and aggregate browser metrics.
Pairing codes, cookies, API keys and transaction payloads stay out of the
browser report.

## Acceptance coverage

| Test area | Evidence |
|---|---|
| End to end | Real runner, broker, scoring worker, PostgreSQL and relay. Validate 1,024 committed and relayed payments and the nine policy settings. |
| Delayed evidence | Check hidden outcomes at batch end and one hour, reveal at two hours, reject rewind, restart the API, advance to maturity and independently reconcile performance and drift. |
| Browser | Pair separate contexts against the restarted API. Walk the prepared cohort in twelve steps. Check policy changes, case, clock, monitoring, deployment rehearsal and exit focus. |
| Access and isolation | Different owner receives 404 for scenario resources. Viewer cannot start a run or write the clock. Logged-out requests receive 401. API tests also check CSRF and origin. |
| Reconnect | End the first real SSE response after 40 real checkpoints. Observe disconnection and reconnection with the last applied cursor in the after parameter. Verify the 100 visible cursors are contiguous and unique. |
| Keyboard and motion | Enter, Space, Escape, arrow navigation, Home and End. Exercise a temporary moving pipeline connector with normal and reduced motion. |
| Offline | Disable network access in the isolated context. Open the local recording, reveal the example outcome and restart it. |

The replay runs through the API integration fixture. The browser joins the
same completed cohort after restart. The empty validation registry may have
no historical model evaluation. Separate governance tests cover rejected
evaluations and deployment history. The browser does not promote models.

## Interpreting the baseline

The 1366 × 768 browser starts with a completed scenario. Timings use a
monotonic test clock from triggering a keyboard action until its target
becomes visible. They include automation and API waits. Initial navigation
includes local ticket creation, pairing and rendering the first 40 of the last 100 events.
Reconnect starts when the disconnected message is observed and includes delivery of the remaining 60 events. Memory uses
Chromium DevTools heap usage after explicit garbage collection, alongside
DOM node counts before and after one guide. These samples cannot establish
a leak or a capacity limit. Phase 9 should repeat across concurrent sessions,
test reconnect bursts and measure publication-to-render latency under load.

## Verified run · 15 December 2026

The [console suite](../reports/phase_8_5_14/riskstream_validation_7343bf20e4b44f1bbb16b96cfbc0d61f/checks.xml)
passed 60 checks and the overlapping [regression suite](../reports/phase_8_5_14/regression.xml)
passed 204. Neither suite skipped any cases. The [Edge baseline](../reports/phase_8_5_14/riskstream_validation_7343bf20e4b44f1bbb16b96cfbc0d61f/browser.json)
records a resume at cursor 4,075 through 4,135 in 1,864 ms. Explanation took
3,680 ms and drift took 1,881 ms. Used heap rose from 2,860,136 to 3,473,272
bytes. DOM nodes rose from 3,738 to 9,287. Check retention across repeated
guide cycles in Phase 9. The visible checkpoint list remained at 100.
