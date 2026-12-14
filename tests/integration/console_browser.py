"""Browser exit check against the real validation cohort in a disposable database."""

import json
import os
import sys
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect, sync_playwright

from riskstream.config import PROJECT_ROOT
from riskstream.console.access import issue


def exercise_console(base, sessions, scenario):
    channel = os.getenv("RISKSTREAM_BROWSER_CHANNEL", "msedge" if sys.platform == "win32" else "chromium")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=channel)
        try:
            evidence = measure(browser, base, sessions, scenario)
            evidence.update(channel=channel, version=browser.version)
        finally:
            browser.close()
    path = Path(os.environ["RISKSTREAM_VALIDATION_DIR"]) / "browser.json"
    path.write_text(json.dumps(evidence, indent=2), encoding="utf8")


def measure(browser, base, sessions, scenario):
    errors = []
    timings = {}
    evidence = {"elapsed_ms": timings, "viewport": [1366, 768], "payments": 1024}
    root = base + "/v1/console/scenarios/" + scenario
    streams = []

    def stream(route):
        # End only the first real SSE response, forcing the browser to reconnect.
        streams.append(parse_qs(urlsplit(route.request.url).query)["after"][0])
        if len(streams) == 1:
            response = route.fetch(url=route.request.url + "&once=true")
            assert response.ok
            # Cut between real checkpoints, leaving 60 rows for the resumed stream.
            chunks = response.body().split(b"\n\n")
            assert chunks[0].startswith(b"retry:") and len(chunks) == 102
            route.fulfill(content_type="text/event-stream", body=b"\n\n".join(chunks[:41]) + b"\n\n")
        else:
            route.continue_()

    def login(owner, viewer):
        pg = browser.new_page(viewport={"width": 1366, "height": 768}, reduced_motion="reduce")
        pg.on("pageerror", lambda error: errors.append(str(error)))
        pg.set_default_timeout(20000)
        if not viewer:
            pg.route("**/events?after=*", stream)
        with sessions.begin() as s:
            code = issue(s, owner, viewer, None if viewer else "demo-analyst")
        pg.goto(base + "/console")
        expect(pg.locator("#code")).to_be_visible()
        pg.fill("#code", code)
        pg.press("#code", "Enter")
        expect(pg.locator("#account")).to_contain_text(owner)
        return pg

    other = login("isolated-owner", True)
    expect(other.locator("#recent option")).to_have_count(0)
    for suffix in ("/overview", "/events?once=true", "/transactions/ieee_3405305/lifecycle", "/clock"):
        assert other.request.get(root + suffix).status == 404
    other.close()
    viewer = login("policy-lab", True)
    expect(viewer.locator("#state")).to_contain_text("COMPLETED")
    expect(viewer.locator("#create")).to_be_hidden()
    viewer.press("#guideNav", "Enter")
    expect(viewer.locator("#guideNew")).to_be_hidden()
    viewer.keyboard.press("Escape")
    csrf = viewer.request.get(base + "/v1/console/session").json()["csrf"]
    assert viewer.request.post(root + "/clock", headers={"Origin": base, "X-CSRF-Token": csrf},
                               data={"elapsed_s": 2592001, "reason": "viewer check"}).status == 403
    viewer.close()

    start = time.perf_counter()
    page = login("policy-lab", False)
    loc = page.locator
    expect(loc("#feed li")).to_have_count(40, timeout=20000)
    timings["navigation_pair_and_40_rows"] = round((time.perf_counter() - start) * 1000)
    expect(loc("#status")).to_contain_text("Disconnected", timeout=10000)
    start = time.perf_counter()
    expect(loc("#status")).to_have_text("Live feed connected", timeout=15000)
    expect(loc("#feed li")).to_have_count(100)
    timings["reconnect_and_remaining_60_rows"] = round((time.perf_counter() - start) * 1000)
    ids = [int(v[1:]) for v in loc("#feed li code").all_text_contents()]
    assert len(ids) == 100 and ids == list(range(ids[0], ids[0] - 100, -1))
    assert streams[1] == str(ids[60]), (streams, ids[60])
    evidence["resumed_cursor"] = ids[60]
    evidence["final_cursor"] = ids[0]
    # The cohort is complete. Exercise the animated state on a temporary pipeline node.
    probe = """() => {
      const stage=document.createElement('div');stage.className='moving';
      const pipeline=document.querySelector('#pipeline');pipeline.prepend(stage);
      const animation=getComputedStyle(stage,'::after').animationName;
      stage.remove();return animation;
    }"""
    assert page.evaluate(probe) == "none"
    page.emulate_media(reduced_motion="no-preference")
    assert page.evaluate(probe) == "flow"
    page.emulate_media(reduced_motion="reduce")
    cdp = page.context.new_cdp_session(page)

    def memory():
        cdp.send("HeapProfiler.collectGarbage")
        return {"heap_bytes": cdp.send("Runtime.getHeapUsage")["usedSize"],
                "dom_nodes": cdp.send("Memory.getDOMCounters")["nodes"]}

    evidence["before_guide"] = memory()
    page.press("#guideNav", "Enter")
    page.press("#guideReuse", "Enter")
    page.press("#guidePause", "Space")
    expect(loc("#guideNext")).to_be_disabled()
    page.press("#guidePause", "Space")

    def advance(name, selector):
        expect(loc("#guideNext")).to_be_enabled(timeout=30000)
        start = time.perf_counter()
        page.press("#guideNext", "Enter")
        expect(loc(selector)).to_be_visible(timeout=30000)
        timings[name] = round((time.perf_counter() - start) * 1000)

    advance("trace", "#steps button:first-child")
    expect(loc("#verdict")).to_contain_text("REVIEW")
    page.press("#steps button:first-child", "ArrowDown")
    expect(loc("#steps button").nth(1)).to_be_focused()
    page.keyboard.press("End")
    expect(loc("#steps button").last).to_be_focused()
    page.keyboard.press("Home")
    expect(loc("#steps button").first).to_be_focused()
    advance("explain", "#xReport")
    advance("policy", "#labResult")
    page.press('[data-cut="40"]', "Enter")
    expect(loc("#labSelected")).to_contain_text("APPROVE")
    page.press('[data-cut="10"]', "Enter")
    expect(loc("#labWarning")).to_contain_text("52 proposed reviews")
    advance("case", "#casePanel")
    advance("clock", "#clockReleased")
    expect(loc("#clockReleased")).to_have_text("32 of 1,024")
    advance("performance", "#perfBody")
    advance("drift", "#driftBody")
    advance("evaluation", "#releaseBody")
    advance("capacity", "#demoSteps")
    advance("rollback", "#demoSteps")
    page.get_by_text("B2 · Canary", exact=True).press("Enter")
    page.get_by_text("B3 · Rollback", exact=True).press("Enter")
    expect(loc("#releasePanel")).to_contain_text("Baseline restored")
    advance("summary", "#releasePanel")
    page.press("#guideNext", "Enter")
    expect(loc("#guideBar")).to_be_hidden()
    expect(loc("#guideNav")).to_be_focused()
    evidence["after_guide"] = memory()
    expect(loc("#feed li")).to_have_count(100)
    page.reload()
    expect(loc("#clockBrief")).to_contain_text("32 of 1,024")
    page.press("#logout", "Enter")
    expect(loc("#code")).to_be_visible()
    assert page.request.get(root + "/overview").status == 401
    page.context.set_offline(True)
    page.goto((PROJECT_ROOT / "docs/console/prototype.html").as_uri())
    expect(loc("header")).to_contain_text("RECORDED DEMO")
    page.locator("nav button").nth(2).press("Enter")
    page.locator("#times button").nth(2).press("Enter")
    expect(loc("#result")).to_have_text("Fraud")
    page.press("#reset", "Enter")
    expect(loc("#result")).to_have_text("Unknown")
    assert not errors, errors
    return evidence
