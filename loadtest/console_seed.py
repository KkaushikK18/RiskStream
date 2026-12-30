"""Build a mature validation replay in a disposable load database for Phase 9.7."""

import time
from pathlib import Path
from uuid import uuid4

import httpx

from loadtest.stack import PORT, Stack
from loadtest.stream import BROKER, RoutedProducer, topics
from riskstream.console.access import issue
from riskstream.console.runner import Runner
from riskstream.storage.database import session_factory
from riskstream.storage.repositories.events import TOPIC_IEEE_SCORED
from riskstream.streaming.consumers import ConsumerRunner, IEEEScoringProcessor
from riskstream.streaming.dead_letter import DeadLetterPublisher
from riskstream.streaming.kafka import consumer, producer
from riskstream.streaming.outbox_relay import OutboxRelay

OWNER = "console-load"
BASE = f"http://127.0.0.1:{PORT}"


def seed(work: Path):
    tag = work.name
    work.mkdir(parents=True, exist_ok=False)
    stack = Stack.create(tag, paysim=False, ieee=True)
    engine = stack.engine()
    try:
        stack.save(work / "stack.json")
        stack.start_api(work)
        sessions = session_factory(engine)
        with topics(tag) as cfg, httpx.Client(base_url=BASE, timeout=45, trust_env=False) as client:
            with sessions.begin() as s:
                code = issue(s, OWNER, False, "load-analyst")
            headers = {"Origin": BASE}
            ticket = client.post(
                "/v1/console/session", json={"code": code}, headers=headers
            ).raise_for_status()
            headers.update({"X-CSRF-Token": ticket.json()["csrf"], "Idempotency-Key": uuid4().hex})
            root = "/v1/console/scenarios"
            job = (
                client.post(root, headers=headers, json=dict(split="val", offset=0, count=1024, rate=50))
                .raise_for_status()
                .json()
            )
            path = root + "/" + job["scenario_id"]
            prod = producer(BROKER, cfg, tag)
            runner = Runner(sessions, prod, cfg.topic_ingested)
            deadline = time.monotonic() + 180
            while client.get(path).raise_for_status().json()["state"] != "draining":
                if time.monotonic() > deadline:
                    raise TimeoutError("Replay stalled")
                if not runner.tick():
                    time.sleep(0.05)
            group = "rs97." + tag
            source = consumer(BROKER, cfg, group, tag)
            source.subscribe([cfg.topic_ingested])
            worker = IEEEScoringProcessor(client, stack.keys["scorer"])
            dlq = DeadLetterPublisher(prod, cfg.topic_dlq, worker.name, group)
            counts = ConsumerRunner(source, worker, dlq, cfg).run(max_messages=1024, idle_exit_s=15)
            if counts != {"applied": 1024}:
                raise RuntimeError(counts)
            relay = OutboxRelay(engine, RoutedProducer(prod, TOPIC_IEEE_SCORED, cfg.topic_scored), cfg)
            while relay.publish_batch()["published"]:
                pass
            final = client.get(path).raise_for_status().json()
            if final["state"] != "completed" or final["counters"]["relayed"] != 1024:
                raise RuntimeError("Incomplete relay")
            clock = (
                client.post(
                    path + "/clock",
                    headers=headers,
                    json=dict(elapsed_s=2592000, reason="Phase 9.7 mature cohort"),
                )
                .raise_for_status()
                .json()
            )
            if clock["observed"] != 32:
                raise RuntimeError("Unexpected coverage")
            (work / "scenario").write_text(job["scenario_id"])
        stack.stop_api()
    except BaseException:
        stack.close(force_drop=True)
        (work / "stack.json").unlink(missing_ok=True)
        raise
    finally:
        engine.dispose()


if __name__ == "__main__":
    from loadtest import environment
    from loadtest.stack import PROJECT_ROOT

    if not environment.verdict(environment.machine()["ram_available_mb"], environment.load_config())[
        "may_start"
    ]:
        raise SystemExit("Insufficient memory")
    import re
    import sys

    tag = sys.argv[1] if len(sys.argv) > 1 else uuid4().hex[:12]
    if not re.fullmatch("[a-f0-9]{12}", tag):
        raise SystemExit("Invalid seed")
    folder = PROJECT_ROOT / "logs/loadtest" / tag
    print(folder, flush=True)
    seed(folder)
