# Phase 9.7 · Console concurrency and browser performance

## Method

Run the host API on loopback port 8100 against a disposable PostgreSQL database. The seed command uses separate Redpanda topics, the console runner, IEEE-CIS scoring worker and routed outbox relay. It requires 1,024 applied validation payments, 1,024 relayed events and 32 observed labels at 30 simulated days. The tests reuse that mature scenario. Each run compares every transaction ID and result plus the outbox row count before and after. Retries intentionally add journal entries.

Each Locust viewer pairs with its own ticket before measurement. One additional presenter retries ieee_3405305, a stored REVIEW. Live timing starts at the retry request with streams already open. Then all viewers disconnect, the presenter retries again, and all viewers reconnect from their previous cursor. Resume timing includes the write and connection setup. Both rounds require the next matching scenario, cursor, transaction and duplicate checkpoint on every admitted stream. This measures one checkpoint per round, without automatic browser backoff. API overload and stream delivery are reported separately.

With the resumed streams still open, paired users request each route in a separate synchronized burst. Explanation concurrency is capped at five and drift at three to limit memory use. Lifecycle, policy and performance use all paired users, including those refused a stream. Response times include body reading and validation. The table uses nearest-rank p95 in milliseconds, rounded. For small samples this is the maximum. These are short probes of a shared scenario, not sustained capacity estimates.

## Measurements on 30 December 2026

| Viewers | Live | Resume | Lifecycle | Explanation | Policy | Performance | Drift |
|---:|---:|---:|---:|---:|---:|---:|---:|
| Target | — | 5000 | 1000 | 5000 | 1000 | 2000 | 5000 |
| 1 | 524 | 67 | 62 | 2879 | 183 | 286 | 1521 |
| 3 | 527 | 90 | 85 | 1150 | 128 | 202 | 4747 |
| 5 | 519 | 129 | 106 | 1789 | 310 | 306 | 4073 |
| 10 | 535 | 175 | 235 | 1852 | 480 | 650 | 4068 |
| 20 | 597 | 277 | 547 | 4098 | 993 | 1618 | **6689** |
| 50 | 547 | 411 | **1305** | 4272 | **2296** | **3469** | **5200** |

The initial ladder completed through 10 before host paging stopped the 20-user step (6,240 pages/s over 10 seconds). The 20 and 50 rows are separate API restarts against the retained cohort. First explanation calls include model initialization. Earlier attempts also hit the paging guard, including a feed-only run. With the test stopped, Windows reported 7,252–9,083 pages/s across a ten-second check. These measurements are sensitive to background work.

At 20 and 50, only 16 streams opened each round. Excess viewers received 503 (4 and 34 respectively), consistent with the API reservation of one quarter of 64 in-flight slots. A separate feed-only pass reproduced both admission counts with admitted resume p95 of 272 and 331 ms. All admitted readers got the expected marker. Resume service for the full audience failed at both levels. At 50, 49 of 50 policy calls returned valid results. Locust recorded one transport failure (status 0, cause unavailable). Route p95 includes successful responses only. All other measured route calls returned valid results.

## Guided presentation

One headless Chromium 161 presenter and two independent HTTP event subscribers shared the replay for three consecutive walkthroughs. The browser watched the matching feed insertion and recorded the second animation frame against the journal timestamp on the same host. This approximates rendering, without measuring physical display latency. The two other subscribers confirmed the same event. The guide checked REVIEW, 32 released outcomes, simulated canary rollback, completion, a bounded 100-entry feed and zero page errors.

| Cycle | Event to screen ms | Explanation ms | Drift ms | Heap after GC, bytes | DOM nodes |
|---:|---:|---:|---:|---:|---:|
| Before | — | — | — | 1,970,532 | 3,712 |
| 1 | 294 | 2804 | 1842 | 3,353,912 | 9,245 |
| 2 | 240 | 470 | 1825 | 3,436,860 | 9,245 |
| 3 | 281 | 711 | 1922 | 3,475,044 | 9,245 |

The event p95 was 294 ms against 2,000 ms. Step times measure navigation until a selector becomes visible. After warm-up, DOM counts held steady and heap grew by 121,132 bytes from cycle one to three. Longer soak testing is needed to assess retained memory. Two previous browser attempts stopped on paging.

For the capstone use one presenter and a small audience. Ten is the highest tested level with full admission and all five route targets met in the first ladder. Keep heavy analytics staggered. The 16-stream admission limit does not establish a safe sustained audience size.

A separate repeat through 10 confirmed full admission, all five targets and unchanged stored results. At 10, live and resume p95 were 537 and 199 ms. Lifecycle, explanation, policy, performance and drift p95 were 257, 1,864, 416, 670 and 3,993 ms.

## Reproduction

Use the project virtual environment, configured IEEE-CIS validation data, serving artifacts, Docker and Playwright Chromium. Set CONSOLE_CHROMIUM to a compatible local headless shell executable if needed. The measured browser used the installed chromium_headless_shell-1260 build.

~~~powershell
docker compose up -d postgres redis redpanda
venv/Scripts/python.exe -m loadtest.console --levels 1 3 5 10 --browser
~~~

Default levels without --levels are 1, 3, 5, 10, 20 and 50. To split runs, add --keep to retain the disposable database. Supply --seed followed by its printed 12-character tag for subsequent runs. Use --feed-only --levels 20 50 to isolate admission, or --browser --levels for the browser alone. Omit --keep on the last run to drop the database. Never publish the ticket or stack files under logs. Respect the host memory and paging stops.

[Raw measurements](../reports/phase_9/9_7_console/) use UTC timestamps. 045834 is the interrupted ladder, 050004 the feed test, 050114 the browser, 050154 and 050232 the larger bursts, and 050315 the repeat. The complete flag indicates the requested workload finished. Check all_admitted, met, status, unchanged and stop separately. Earlier stopped attempts are kept locally.
