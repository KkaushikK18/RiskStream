"""Phase 9.9 isolated dependency and process interruption checks."""

import json
import select
import socket
import socketserver
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import psutil
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from loadtest.environment import load_config
from loadtest.recovery_stream import BASE, check, stream_test
from loadtest.stack import PROJECT_ROOT, Stack, database_name
from loadtest.stream import topics
from riskstream.config import AppConfig, StreamingConfig
from riskstream.console.access import issue
from riskstream.features.online_store import RedisFeatureStore


class Forward(socketserver.BaseRequestHandler):
    def handle(self):
        if self.server.offline:
            return
        try:
            with socket.create_connection(("127.0.0.1", self.server.destination), timeout=5) as pg:
                while not self.server.offline:
                    for src in select.select([self.request, pg], [], [], 0.05)[0]:
                        buf = src.recv(65536)
                        if not buf:
                            return
                        if src is pg:
                            if self.server.delay:
                                self.server.waiting.set()
                                time.sleep(self.server.delay)
                        (self.request if src is pg else pg).sendall(buf)
        except OSError:
            return


@contextmanager
def postgres_gate(stack):
    url = make_url(stack.app_url)
    check(
        url.database == database_name(stack.tag) and url.port == 5433 and url.host == "127.0.0.1",
        "Unexpected database",
    )
    with local_gate(5433) as gate:
        stack.app_url = url.set(port=gate.server_address[1]).render_as_string(hide_password=False)
        yield gate


@contextmanager
def local_gate(port):
    with socketserver.ThreadingTCPServer(("127.0.0.1", 0), Forward) as gate:
        gate.destination = port
        gate.offline = False
        gate.delay = 0
        gate.waiting = threading.Event()
        gate.daemon_threads = True
        thread = threading.Thread(target=gate.serve_forever, daemon=True)
        thread.start()
        try:
            yield gate
        finally:
            gate.offline = True
            gate.shutdown()
            thread.join()


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True, timeout=40).strip()


@contextmanager
def private_cache(stack):
    cid = docker(
        "run",
        "-d",
        "--rm",
        "--name",
        "rs99-" + stack.tag,
        "-p",
        "127.0.0.1::6379",
        "--memory",
        "64m",
        "redis:7.4-alpine",
        "redis-server",
        "--save",
        "",
        "--appendonly",
        "no",
    )
    try:
        endpoint = docker("port", cid, "6379/tcp")
        check(endpoint.startswith("127.0.0.1:"), "Expected loopback Redis")
        stack.redis_url = f"redis://{endpoint}/0"
        store = RedisFeatureStore.from_url(stack.redis_url, StreamingConfig.load(), (24, 168))
        yield cid, store
    finally:
        docker("rm", "-f", cid)


def payment(tag, i):
    timestamp = AppConfig.load().simulation_epoch + timedelta(hours=699)
    return dict(
        transaction_id=f"probe_{tag}_{i}",
        timestamp=timestamp.isoformat(),
        type="TRANSFER",
        amount=1500.0,
        orig_account_id=f"C100{i}",
        dest_account_id=f"C200{i}",
        orig_balance_before=1500.0,
        dest_type="CUSTOMER",
    )


def ready_cache(store):
    # Both histories start empty. Each probe uses two previously unseen accounts.
    now = int(time.time() * 1000)
    store.write_meta(
        bootstrap_completed_at_ms=now,
        window_floor=0,
        layout=store.cfg.namespace,
        relay_heartbeat_ms=now,
        consumer_heartbeat_ms=now,
        consumer_state="running",
    )


def score(client, stack, body, expected=201):
    start = time.monotonic()
    r = client.post("/v1/score", headers={"X-API-Key": stack.keys["scorer"]}, json=body)
    check(r.status_code == expected, f"Expected {expected}, got {r.status_code} for {body['transaction_id']}")
    data = r.json()
    if expected == 503:
        check(
            data["error"]["code"] == "dependency_unavailable" and r.headers.get("Retry-After"),
            "Wrong error contract",
        )
    return dict(
        status=r.status_code,
        ms=round((time.monotonic() - start) * 1000, 1),
        source=data.get("feature_source"),
        error=data.get("error", {}).get("code"),
        decision=data.get("decision"),
    )


def no_writes(engine, tid):
    with engine.connect() as c:
        for table in ("transactions", "predictions", "outbox_events"):
            field = "payload->>'transaction_id'" if table == "outbox_events" else "transaction_id"
            check(
                not c.scalar(text(f"SELECT count(*) FROM {table} WHERE {field}=:tid"), {"tid": tid}),
                "Partial write in " + table,
            )


def dependencies(stack, engine, client, gate, cid, store, report, bodies):
    ready_cache(store)
    before = score(client, stack, bodies[0])
    check(before["source"] == "redis", "Redis baseline unavailable")
    docker("pause", cid)
    try:
        health = client.get("/health/ready").raise_for_status().json()["status"]
        during = score(client, stack, bodies[1])
    finally:
        docker("unpause", cid)
    ready_cache(store)
    after = score(client, stack, bodies[2])
    report["redis"] = dict(before=before, during=during, readiness=health, after=after)
    check(
        health == "degraded" and during["source"] == "postgres_fallback" and after["source"] == "redis",
        "Redis fallback failed",
    )
    print("Redis fallback and restoration verified", flush=True)
    gate.delay = 0.025
    try:
        delayed = score(client, stack, bodies[3])
    finally:
        gate.delay = 0
    gate.offline = True
    try:
        time.sleep(0.2)
        check(client.get("/health/live").status_code == 200, "Liveness lost")
        check(client.get("/health/ready").status_code == 503, "Readiness stayed green")
        failed = score(client, stack, bodies[4], 503)
        no_writes(engine, bodies[4]["transaction_id"])
    finally:
        gate.offline = False
    recovered = score(client, stack, bodies[4])
    report["postgres"] = dict(
        delay_per_read_ms=25,
        delayed=delayed,
        live=200,
        ready=503,
        failure=failed,
        partial_writes=0,
        retry=recovered,
    )
    with engine.begin() as c:
        c.execute(
            text("""CREATE FUNCTION rs99_full() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN RAISE EXCEPTION 'isolated storage fault' USING ERRCODE='53100'; END $$""")
        )
        c.execute(
            text(
                "CREATE TRIGGER rs99 BEFORE INSERT ON outbox_events FOR EACH ROW EXECUTE FUNCTION rs99_full()"
            )
        )
    try:
        failed = score(client, stack, bodies[5], 503)
        no_writes(engine, bodies[5]["transaction_id"])
    finally:
        with engine.begin() as c:
            c.execute(text("DROP TRIGGER rs99 ON outbox_events"))
            c.execute(text("DROP FUNCTION rs99_full()"))
    report["storage"] = dict(
        sqlstate="53100", failure=failed, partial_writes=0, retry=score(client, stack, bodies[5])
    )
    metrics = client.get("/metrics").raise_for_status().text
    report["dependency_errors"] = {
        name: sum(
            float(line.split()[-1])
            for line in metrics.splitlines()
            if line.startswith("riskstream_dependency_errors_total{") and f'dependency="{name}"' in line
        )
        for name in ("database", "redis")
    }
    check(all(report["dependency_errors"].values()), "Missing dependency signals")
    print("Database faults verified", flush=True)


def restart(stack, work, engine, client, body, report, gate, interrupted):
    with Session(engine) as s, s.begin():
        code = issue(s, "recovery", False, "operator")
    headers = {"Origin": BASE}
    session = client.post("/v1/console/session", headers=headers, json={"code": code}).raise_for_status()
    headers.update({"X-CSRF-Token": session.json()["csrf"], "Idempotency-Key": uuid4().hex})
    url = "/v1/console/scenarios"
    spec = dict(split="val", offset=0, count=1, rate=1)
    created = client.post(url, headers=headers, json=spec).raise_for_status().json()
    path = url + "/" + created["scenario_id"]
    before = client.get(path).raise_for_status().json()
    children = psutil.Process(stack.api.pid).children(recursive=True)
    with ThreadPoolExecutor(max_workers=1) as pool:
        gate.waiting.clear()
        gate.delay = 1
        request = pool.submit(score, client, stack, interrupted)
        try:
            check(gate.waiting.wait(5), "No in-flight database operation")
            stack.stop_api()
            try:
                request.result(timeout=10)
            except httpx.TransportError as exc:
                interruption = type(exc).__name__
            else:
                raise RuntimeError("Request was not interrupted")
        finally:
            gate.delay = 0
    no_writes(engine, interrupted["transaction_id"])
    _, alive = psutil.wait_procs(children, timeout=10)
    check(not alive, "Old API still running")
    restarted = work / "restarted"
    restarted.mkdir()
    seconds = stack.start_api(restarted)
    after = client.get(path).raise_for_status().json()
    replay = client.post(url, headers=headers, json=spec).raise_for_status().json()
    check(
        before == after and created["scenario_id"] == replay["scenario_id"], "Scenario changed across restart"
    )
    retry = score(client, stack, body, 200)
    check(retry["decision"] == report["redis"]["before"]["decision"], "Changed decision")
    report["api"] = dict(
        interrupted=interruption,
        reissued=score(client, stack, interrupted),
        restart_s=seconds,
        scenario_preserved=True,
        cursor=after["cursor"],
        retry=retry,
    )
    print("Restart verified", flush=True)


def run():
    cfg = load_config()
    tag = uuid4().hex[:10]
    work = PROJECT_ROOT / "logs/loadtest" / tag
    work.mkdir(parents=True)
    out = (
        PROJECT_ROOT / "reports/phase_9/9_9_recovery" / (datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + tag)
    )
    out.mkdir(parents=True)
    print(out, flush=True)
    check(
        psutil.virtual_memory().available / 2**20 >= cfg["safety"]["start_min_available_mb"],
        "Insufficient RAM",
    )
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 8100))
    bodies = [payment(tag, i) for i in range(13)]
    report = dict(tag=tag, complete=False)
    try:
        with (
            Stack.create(tag, paysim=False, ieee=True) as stack,
            private_cache(stack) as (cid, store),
            postgres_gate(stack) as gate,
        ):
            engine = stack.engine()
            try:
                stack.start_api(work)
                with httpx.Client(base_url=BASE, trust_env=False, timeout=20) as client:
                    dependencies(stack, engine, client, gate, cid, store, report, bodies)
                    restart(stack, work, engine, client, bodies[0], report, gate, bodies[-1])
                    with topics(tag) as cfg_stream, local_gate(19092) as broker_gate:
                        stream_test(
                            stack,
                            engine,
                            cfg_stream,
                            broker_gate,
                            bodies[6:-1],
                            report,
                            cfg["slo"]["worker_recovery_s"],
                        )
                expected = sorted(b["transaction_id"] for b in bodies)
                with engine.connect() as c:
                    for query in [
                        "SELECT transaction_id FROM transactions",
                        "SELECT transaction_id FROM predictions",
                        "SELECT payload->>'transaction_id' FROM outbox_events WHERE published_at IS NOT NULL",
                    ]:
                        check(sorted(c.scalars(text(query))) == expected, "Unexpected committed IDs")
                report["exact_ids"] = len(expected)
            finally:
                engine.dispose()
        report["complete"] = True
    finally:
        (out / "recovery.json").write_text(json.dumps(report, indent=2) + "\n")
    print(report["worker"], flush=True)
    return 0 if report["worker"]["met"] else 1


if __name__ == "__main__":
    raise SystemExit(run())
