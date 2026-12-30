"""Fixed-rate open arrivals. Run only as a child of loadtest.spike."""

import json
import os
import sys
import time
from pathlib import Path

import gevent
from gevent.queue import Queue
from locust.clients import HttpSession
from locust.env import Environment


def run():
    work = Path(sys.argv[1])
    plan = json.loads((work / "plan.json").read_text())
    env = Environment()
    idle = Queue()
    for _ in range(plan["concurrency"]):
        client = HttpSession(plan["host"], env.events.request, None)
        client.trust_env = False
        client.headers.update({"X-API-Key": os.environ["LOAD_API_KEY"], "Content-Type": "application/json"})
        idle.put(client)
    with (work / "bodies.jsonl").open() as bodies, (work / "events.csv").open("w", buffering=1) as log:

        def send(client, body, tid, due):
            start = time.monotonic()
            try:
                r = client.post("/v1/score", data=body, timeout=plan["timeout"])
                status = str(r.status_code) if r.status_code else type(r.error).__name__
                elapsed = (time.monotonic() - start) * 1000
                log.write(f"{due:.5f},{start - origin:.6f},{elapsed:.3f},{status},{tid}\n")
            finally:
                idle.put(client)

        offset = 0
        origin = time.monotonic()
        (work / "origin").write_text(str(origin))
        for name, rate, seconds in plan["steps"]:
            print(name, rate, seconds, flush=True)
            for i in range(rate * seconds):
                body = next(bodies)
                tid = json.loads(body)["transaction_id"]
                due = offset + i / rate
                gevent.sleep(max(0, origin + due - time.monotonic()))
                if idle.empty() or time.monotonic() - origin - due >= 1:
                    log.write(f"{due:.5f},{time.monotonic() - origin:.6f},0,unsent,{tid}\n")
                else:
                    gevent.spawn(send, idle.get(), body, tid, due)
            offset += seconds
        gevent.sleep(max(0, origin + offset - time.monotonic()))
        while idle.qsize() < plan["concurrency"]:
            gevent.sleep(0.05)


if __name__ == "__main__":
    run()
