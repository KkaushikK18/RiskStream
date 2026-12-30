"""Headless guided walkthrough with two independent SSE subscribers."""

import json
import os
import sys
import time
from contextlib import ExitStack
from datetime import datetime
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

BASE = "http://127.0.0.1:8100"
ROOT = BASE + "/v1/console"
STEPS = [
    ("trace", "#steps button:first-child"),
    ("explanation", "#xReport"),
    ("policy_lab", "#labResult"),
    ("case", "#casePanel"),
    ("clock", "#clockReleased"),
    ("performance", "#perfBody"),
    ("drift", "#driftBody"),
    ("evaluation", "#releaseBody"),
    ("capacity", "#demoSteps"),
    ("rollback", "#demoSteps"),
    ("summary", "#releasePanel"),
]


def run(spec):
    path = ROOT + "/scenarios/" + spec["scenario"]
    errors = []
    with sync_playwright() as playwright, ExitStack() as stack:
        browser = playwright.chromium.launch(executable_path=os.getenv("CONSOLE_CHROMIUM"))
        stack.callback(browser.close)
        page = browser.new_page(viewport={"width": 1366, "height": 768}, reduced_motion="reduce")
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.set_default_timeout(30000)
        loc = page.locator
        page.goto(BASE + "/console")
        page.fill("#code", spec["codes"][0])
        page.press("#code", "Enter")
        expect(loc("#feed li")).to_have_count(100, timeout=30000)
        csrf = page.request.get(ROOT + "/session").json()["csrf"]
        cursor = page.request.get(path).json()["cursor"]
        streams = []
        for ticket in spec["codes"][1:]:
            client = stack.enter_context(httpx.Client(timeout=30, trust_env=False))
            client.post(ROOT + "/session", headers={"Origin": BASE}, json={"code": ticket}).raise_for_status()
            response = stack.enter_context(client.stream("GET", path + f"/events?after={cursor}"))
            response.raise_for_status()
            streams.append(response.iter_lines())
        cdp = page.context.new_cdp_session(page)

        def memory():
            cdp.send("HeapProfiler.collectGarbage")
            return dict(
                heap_bytes=cdp.send("Runtime.getHeapUsage")["usedSize"],
                nodes=cdp.send("Memory.getDOMCounters")["nodes"],
            )

        report = dict(chromium=browser.version, before=memory(), cycles=[])
        for _ in range(spec["cycles"]):
            cursor += 1
            page.evaluate(
                """id=>{
                window.paintTime=null;
                const observer=new MutationObserver(()=>{
                    if(document.querySelector('#feed li code')?.textContent==='#'+id){
                        observer.disconnect();
                        requestAnimationFrame(()=>requestAnimationFrame(()=>window.paintTime=Date.now()));
                    }
                });
                observer.observe(document.querySelector('#feed'),{childList:true,subtree:true});
            }""",
                cursor,
            )
            retry = page.request.post(
                path + "/transactions/ieee_3405305/retry",
                headers={"Origin": BASE, "X-CSRF-Token": csrf, "Idempotency-Key": uuid4().hex},
            )
            assert retry.ok and retry.json()["decision"] == "REVIEW"
            page.wait_for_function("()=>window.paintTime!==null")
            events = [
                json.loads(next(line[6:] for line in lines if line.startswith("data: "))) for lines in streams
            ]
            event = events[0]
            assert events[1] == event and event["cursor"] == cursor and event["kind"] == "duplicate"
            delay = (
                page.evaluate("window.paintTime")
                - datetime.fromisoformat(event["recorded_at"]).timestamp() * 1000
            )
            assert delay >= 0
            page.press("#guideNav", "Enter")
            page.press("#guideReuse", "Enter")
            times = {}
            for name, selector in STEPS:
                expect(loc("#guideNext")).to_be_enabled(timeout=30000)
                start = time.perf_counter()
                page.press("#guideNext", "Enter")
                expect(loc(selector)).to_be_visible(timeout=30000)
                times[name] = round((time.perf_counter() - start) * 1000)
                if name == "trace":
                    expect(loc("#verdict")).to_contain_text("REVIEW")
                if name == "clock":
                    expect(loc("#clockReleased")).to_have_text("32 of 1,024")
                if name == "rollback":
                    page.get_by_text("B2 · Canary", exact=True).press("Enter")
                    page.get_by_text("B3 · Rollback", exact=True).press("Enter")
                    expect(loc("#releasePanel")).to_contain_text("Baseline restored")
            page.press("#guideNext", "Enter")
            expect(loc("#guideBar")).to_be_hidden()
            expect(loc("#feed li")).to_have_count(100)
            assert not errors, errors
            report["cycles"].append(dict(event_to_screen_ms=round(delay, 2), steps_ms=times, after=memory()))
        print(json.dumps(report), flush=True)


if __name__ == "__main__":
    run(json.load(sys.stdin))
