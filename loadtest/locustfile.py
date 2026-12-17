"""Phase 9 Locust workloads. Run through `python -m loadtest.run` or `python -m loadtest.ladder`, which prepare the
stack, the bodies and the environment variables below. Never import riskstream here: Locust runs on gevent.

Users (select one class per run on the Locust command line):
* PaySimScorer  POST /v1/score            one fresh PaySim payment per request
* IEEEScorer    POST /v1/ieee-cis/score   one fresh canonical IEEE-CIS row per request

Environment:
  LOAD_BODIES          JSON Lines file of request bodies (written by loadtest.payloads)
  LOAD_API_KEY         scorer key for this run
  LOAD_RATE_PER_USER   requests per second per user (default 1)
  LOAD_ARRIVALS        poisson (default) or constant
  LOAD_REQUEST_LOG     optional CSV: start epoch s, duration ms, ok, error
  LOAD_TIMEOUT_S       client timeout per request (default 10)
  LOAD_CYCLE           1: reuse the file when it ends, with unique ids (ladder runs). 0: stop when it ends
  LOAD_ID_SUFFIX       with LOAD_CYCLE, appended to every id as _<suffix>p<pass> so no id repeats across levels
  LOAD_BODY_OFFSET     with LOAD_CYCLE, first body index (continues where the previous level stopped)
  LOAD_BODY_LINES      with LOAD_CYCLE, number of lines in LOAD_BODIES
Without LOAD_CYCLE every body is sent at most once; when the file is exhausted the run stops.
"""

from __future__ import annotations

import json
import os
import random
import time

from locust import HttpUser, constant_throughput, events, task

from loadtest.ids import unique_id

_RATE = float(os.environ.get("LOAD_RATE_PER_USER", "1"))
_TIMEOUT = float(os.environ.get("LOAD_TIMEOUT_S", "10"))
_CYCLE = os.environ.get("LOAD_CYCLE") == "1"
_SUFFIX = os.environ.get("LOAD_ID_SUFFIX", "")
_STATE = {"file": None, "pass": 0, "exhausted": False}
_LOG = None


def _open():
    f = open(os.environ["LOAD_BODIES"], encoding="utf-8")  # noqa: SIM115 - shared for the run
    if _CYCLE:
        lines = int(os.environ["LOAD_BODY_LINES"])
        offset = int(os.environ.get("LOAD_BODY_OFFSET", "0"))
        _STATE["pass"], skip = divmod(offset, lines)
        for _ in range(skip):
            f.readline()
    _STATE["file"] = f
    return f


def _next_body() -> str | None:
    f = _STATE["file"] or _open()
    line = f.readline()
    if not line:
        if not _CYCLE:
            return None
        f.seek(0)
        _STATE["pass"] += 1
        line = f.readline()
    if not _CYCLE:
        return line
    body = json.loads(line)
    body["transaction_id"] = unique_id(body["transaction_id"], _SUFFIX, _STATE["pass"])
    return json.dumps(body, separators=(",", ":"))


@events.request.add_listener
def _log_request(request_type, name, response_time, start_time=None, exception=None, **_):
    """One line per request (start epoch s, duration ms, ok, error) for per-window and in-flight analysis."""
    global _LOG
    path = os.environ.get("LOAD_REQUEST_LOG")
    if not path or start_time is None:
        return
    if _LOG is None:
        # Line-buffered: the safety rule may kill Locust, and every logged request must survive that.
        _LOG = open(path, "w", encoding="utf-8", buffering=1)  # noqa: SIM115 - kept open for the run
    error = "" if exception is None else str(exception).replace(",", ";").replace("\n", " ")[:60]
    _LOG.write(f"{start_time:.6f},{response_time:.3f},{0 if exception else 1},{error}\n")


@events.quitting.add_listener
def _on_quit(environment, **_):
    if _LOG is not None:
        _LOG.flush()
    if _STATE["exhausted"]:
        print("LOAD_BODIES_EXHAUSTED", flush=True)


def _poisson(rate: float):
    """Open-model arrivals: each user keeps an absolute schedule t_k = t_(k-1) + Exp(rate).

    Waiting until the next scheduled time (not a fresh exponential gap after the response) keeps the rate
    independent of response time, so N users at rate r form a Poisson process at N x r, like independent
    customers. If a response overruns the next arrival, the request starts at once and the schedule is kept.
    Constant throughput instead keeps each user's phase, so users spawned together arrive together in bursts.
    """

    def wait(user):
        now = time.monotonic()
        nxt = getattr(user, "_next_arrival", None)
        nxt = (now if nxt is None else nxt) + random.expovariate(rate)
        user._next_arrival = nxt
        return max(0.0, nxt - now)
    return wait


class _Scorer(HttpUser):
    abstract = True
    path = ""
    name = ""
    wait_time = (_poisson(_RATE) if os.environ.get("LOAD_ARRIVALS", "poisson") == "poisson"
                 else constant_throughput(_RATE))

    def on_start(self):
        self.client.headers.update({"X-API-Key": os.environ["LOAD_API_KEY"], "Content-Type": "application/json"})

    @task
    def score(self):
        body = _next_body()
        if body is None:
            _STATE["exhausted"] = True
            self.environment.runner.quit()
            return
        with self.client.post(self.path, data=body, name=self.name, catch_response=True, timeout=_TIMEOUT) as r:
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
