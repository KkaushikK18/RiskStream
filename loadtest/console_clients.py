"""Locust clients in a dedicated process. Read ephemeral tickets only from stdin."""

import json
import sys
import time
from collections import Counter
from uuid import uuid4

import gevent
from locust.clients import HttpSession
from locust.env import Environment

BASE = "http://127.0.0.1:8100"
ROOT = "/v1/console"
TID = "ieee_3405305"


def parallel(fn, clients):
    jobs = [gevent.spawn(fn, client) for client in clients]
    gevent.joinall(jobs, raise_error=True)
    return [job.value for job in jobs]


def run(spec):
    env = Environment()
    path = ROOT + "/scenarios/" + spec["scenario"]
    payment = path + "/transactions/" + TID
    clients = []
    for ticket in spec["codes"]:
        session = HttpSession(BASE, env.events.request, None)
        session.trust_env = False
        response = session.post(
            ROOT + "/session", headers={"Origin": BASE}, json={"code": ticket}, timeout=15
        )
        response.raise_for_status()
        session.headers.update({"Origin": BASE, "X-CSRF-Token": response.json()["csrf"]})
        clients.append(session)
    presenter, viewers = clients[0], clients[1:]
    result = {"users": len(viewers), "rounds": [], "routes": {}}
    cursor = presenter.get(path, timeout=10).json()["cursor"]

    def emit():
        r = presenter.post(payment + "/retry", headers={"Idempotency-Key": uuid4().hex}, timeout=15)
        r.raise_for_status()
        if r.json()["decision"] != "REVIEW":
            raise ValueError("Stored decision changed")

    def connect(session):
        response = session.get(path + "/events?after=" + str(cursor), name="stream", stream=True, timeout=15)
        if response.status_code != 200:
            status = response.status_code
            response.close()
            return status
        return response

    def read(response):
        for line in response.iter_lines(chunk_size=1):
            if line.startswith(b"data: "):
                data = json.loads(line[6:])
                if (
                    data["scenario_id"] != spec["scenario"]
                    or data["cursor"] != cursor + 1
                    or data["kind"] != "duplicate"
                    or data["transaction_id"] != TID
                ):
                    raise ValueError("Unexpected checkpoint")
                return round(1000 * (time.perf_counter() - start), 2)
        raise RuntimeError("Stream closed before checkpoint")

    for index in range(2):
        start = time.perf_counter()
        if index:
            emit()  # checkpoint written while every viewer is disconnected
        responses = parallel(connect, viewers)
        opened = [r for r in responses if not isinstance(r, int)]
        rejected = Counter(str(r) for r in responses if isinstance(r, int))
        if not opened or rejected.keys() - {"503"}:
            raise RuntimeError(f"Stream admission failed: {rejected}")
        if not index:
            start = time.perf_counter()
            emit()
        elapsed = parallel(read, opened)
        result["rounds"].append({"admitted": len(opened), "rejected": dict(rejected), "elapsed_ms": elapsed})
        cursor += 1
        if not index:
            for r in opened:
                r.close()
            gevent.sleep(1)
    for name, url in (
        []
        if spec["feed_only"]
        else [
            ("lifecycle", payment + "/lifecycle"),
            ("explanation", payment + "/explanation"),
            ("policy_lab", payment + "/policy-lab?review=0.1"),
            ("performance", path + "/performance"),
            ("drift", path + "/performance?view=drift"),
        ]
    ):

        def request(session, url=url, name=name):
            began = time.perf_counter()
            r = session.get(url, name=name, timeout=60)
            if r.status_code == 0:
                return ("transport_" + type(r.error).__name__, None)
            valid = False
            if r.status_code == 200:
                data = r.json()
                valid = data.get("scenario_id", spec["scenario"]) == spec["scenario"]
                if name == "lifecycle":
                    valid &= (
                        data["transaction_id"] == TID and data["trace"]["prediction"]["decision"] == "REVIEW"
                    )
                if name == "explanation":
                    valid &= (
                        data["transaction_id"] == TID
                        and data["policy"]["decision"] == "REVIEW"
                        and bool(data["contributions"])
                    )
                if name == "policy_lab":
                    valid &= data["size"] == 1024 and data["proposed"]["counts"]["REVIEW"] == 52
                if name in ("performance", "drift"):
                    valid &= data.get("overall", data)["payments"] == 1024
                if name == "drift":
                    valid &= data["drift"]["evaluated"]
            return (
                str(r.status_code) if valid or r.status_code != 200 else "invalid",
                round((time.perf_counter() - began) * 1000, 2),
            )

        # Keep expensive analytics bursts bounded on the 6 GB host.
        limit = 3 if name == "drift" else 5 if name == "explanation" else len(viewers)
        batch = viewers[:limit]
        start = time.perf_counter()
        values = parallel(request, batch)
        result["routes"][name] = {
            "clients": len(batch),
            "status": dict(Counter(k for k, _ in values)),
            "elapsed_ms": [v for k, v in values if k == "200"],
            "burst_s": round(time.perf_counter() - start, 3),
        }
    for r in opened:
        r.close()
    for session in clients:
        session.close()
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    run(json.load(sys.stdin))
