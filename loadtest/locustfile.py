"""Phase 9 Locust workloads. Run through `python -m loadtest.run`, which prepares the stack, the bodies and the
environment variables below. Never import riskstream here: Locust runs on gevent.

Users (select one class per run on the Locust command line):
* PaySimScorer  POST /v1/score            one fresh PaySim payment per request
* IEEEScorer    POST /v1/ieee-cis/score   one fresh canonical IEEE-CIS row per request

Offered load: each user sends at most LOAD_RATE_PER_USER requests per second (constant throughput), so the
offered rate is users x rate. The measured successful rate can be lower; that is what Phase 9 measures.

Environment:
  LOAD_BODIES          JSON Lines file of request bodies (written by loadtest.payloads)
  LOAD_API_KEY         scorer key for this run
  LOAD_RATE_PER_USER   requests per second per user (default 1)
Every body is sent at most once. When the file is exhausted the run stops and the summary says so.
"""

from __future__ import annotations

import os

from locust import HttpUser, constant_throughput, events, task

_BODIES = None
_EXHAUSTED = {"value": False}


def _next_body() -> str | None:
    global _BODIES
    if _BODIES is None:
        _BODIES = open(os.environ["LOAD_BODIES"], encoding="utf-8")  # noqa: SIM115 - shared for the run
    line = _BODIES.readline()
    return line or None


@events.quitting.add_listener
def _report_exhaustion(environment, **_):
    if _EXHAUSTED["value"]:
        print("LOAD_BODIES_EXHAUSTED", flush=True)


class _Scorer(HttpUser):
    abstract = True
    path = ""
    name = ""
    wait_time = constant_throughput(float(os.environ.get("LOAD_RATE_PER_USER", "1")))

    def on_start(self):
        self.client.headers.update({"X-API-Key": os.environ["LOAD_API_KEY"], "Content-Type": "application/json"})

    @task
    def score(self):
        body = _next_body()
        if body is None:
            _EXHAUSTED["value"] = True
            self.environment.runner.quit()
            return
        with self.client.post(self.path, data=body, name=self.name, catch_response=True) as r:
            # 201 = new decision. Anything else is a failure for a fresh body (200 would mean a duplicate id).
            if r.status_code == 201:
                r.success()
            else:
                code = ""
                try:
                    code = r.json()["error"]["code"]
                except Exception:
                    pass
                r.failure(f"HTTP {r.status_code} {code}".strip())


class PaySimScorer(_Scorer):
    path = name = "/v1/score"


class IEEEScorer(_Scorer):
    path = name = "/v1/ieee-cis/score"
