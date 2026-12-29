"""Phase 9.6. Drive one isolated broker -> worker -> API -> outbox -> sink pipeline."""
import argparse
import json
import math
import os
import subprocess
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import psutil
from sqlalchemy import text

from loadtest import environment
from loadtest.monitor import Sampler, summarize_samples
from loadtest.payloads import ieee_scenario
from loadtest.safety import SafetyGuard
from loadtest.stack import PORT, PROJECT_ROOT, Stack

BROKER = "127.0.0.1:19092"
now = time.monotonic


def compare(expected, actual):
    left, right = Counter(iter(expected)), Counter(iter(actual))
    return dict(missing=sum((left - right).values()), unexpected=len(right.keys() - left.keys()),
                duplicates=sum(right.values()) - len(right), count=right.total(),
                ok=left == right and len(right) == right.total())


def latency(values):
    a = sorted(values)
    return {f"p{q}": round(1000 * a[math.ceil(len(a)*q/100)-1], 2) if a else None for q in (50, 95, 99)}


class RoutedProducer:
    """Allow only the expected logical outbox topic and publish into the run namespace."""
    def __init__(self, producer, logical, isolated):
        self.producer, self.logical, self.isolated = producer, logical, isolated

    def produce(self, topic, **kw):
        if topic != self.logical:
            raise ValueError("Unexpected outbox topic")
        self.producer.produce(self.isolated, **kw)

    def poll(self, timeout):
        return self.producer.poll(timeout)

    def flush(self, timeout):
        return self.producer.flush(timeout)


@contextmanager
def topics(tag):
    from confluent_kafka.admin import AdminClient

    from riskstream.config import StreamingConfig
    from riskstream.streaming.kafka import ensure_topics

    prefix = "rs96." + tag
    cfg = StreamingConfig.load(namespace=prefix, **{"topic_" + k: prefix + "." + k
                               for k in ("scored", "ingested", "labeled", "dlq")})
    result = ensure_topics(BROKER, cfg)
    created = [t for t, status in result.items() if status == "created" and t.startswith(prefix + ".")]
    try:
        if len(created) != 4:
            raise RuntimeError(f"Failed to allocate isolated topics: {result}")
        yield cfg
    finally:
        if created:
            admin = AdminClient({"bootstrap.servers": BROKER})
            for future in admin.delete_topics(created, operation_timeout=20).values():
                future.result(30)


def reconcile(engine, tag, ieee, sent, ack, scored, received):
    with engine.connect() as c:
        if ieee:
            rows = c.execute(text("SELECT transaction_id FROM ieee_replay_scores WHERE scenario_id=:s"),
                             {"s": ieee_scenario(tag)}).scalars().all()
        else:
            rows = c.execute(text("SELECT transaction_id FROM predictions")).scalars().all()
        outbox = c.execute(text("SELECT event_id, payload, published_at FROM outbox_events")).all()
    key = "source_transaction_id" if ieee else "transaction_id"
    pairs = [(p[key], eid) for eid, p, _ in outbox]
    return {"broker": compare(sent, ack), "api_created": compare(sent, scored),
            "stored": compare(sent, rows), "outbox": compare(sent, [tid for tid, _ in pairs]),
            "published": compare(sent, [p[key] for _, p, at in outbox if at]),
            "downstream": compare(sent, [tid for tid, _ in received]),
            "event_identity": compare(pairs, received)}


def pipeline(stack, cfg, work, args, sampler, result):
    from loadtest.run import ieee_stages, scrape, stage_quantiles
    from riskstream.features.online_store import RedisFeatureStore
    from riskstream.storage.repositories.events import TOPIC_IEEE_SCORED, TOPIC_SCORED
    from riskstream.storage.repositories.ieee_replay import event_key
    from riskstream.streaming.consumers import (
        ConsumerRunner,
        FeatureUpdateProcessor,
        IEEEScoringProcessor,
        ScoringProcessor,
        StopFlag,
    )
    from riskstream.streaming.dead_letter import DeadLetterPublisher
    from riskstream.streaming.kafka import consumer, group_lag, producer
    from riskstream.streaming.outbox_relay import OutboxRelay
    from riskstream.streaming.schemas import IEEEScored, dumps, parse

    ieee = stack.ieee
    group = "rs96." + stack.tag
    sent, ack, scored, received, finished, service = {}, {}, [], [], {}, []
    stop = StopFlag()
    inputs = producer(BROKER, cfg, group + ".source")
    output = RoutedProducer(producer(BROKER, cfg, group + ".relay"),
                            TOPIC_IEEE_SCORED if ieee else TOPIC_SCORED, cfg.topic_scored)
    engine = stack.engine()
    relay = OutboxRelay(engine, output, cfg)
    result['partitions'] = cfg.partitions
    result["sink"] = "schema validation" if ieee else "Redis feature application"
    samples = result["samples"] = []
    with ExitStack() as resources:
        resources.callback(engine.dispose)
        client = resources.enter_context(httpx.Client(base_url=f"http://127.0.0.1:{PORT}", trust_env=False, timeout=10))
        scorer = (IEEEScoringProcessor if ieee else ScoringProcessor)(client, stack.keys["scorer"])
        if not ieee:
            store = RedisFeatureStore.from_url(stack.redis_url, cfg, (24, 168))
            resources.callback(store.clear_namespace)
            # Empty stream-only namespace. Historical scoring reads PostgreSQL.
            store.write_meta(bootstrap_completed_at_ms=int(time.time()*1000), window_floor=0)
            features = FeatureUpdateProcessor(store)

        class Stage:
            def __init__(self, name):
                self.name = name

            def heartbeat(self, state, lag):
                pass

            def handle(self, msg):
                data = json.loads(msg.value())
                if self.name == "score":
                    start = now()
                    outcome = scorer.handle(msg)
                    service.append(now()-start)
                    if outcome == "applied":
                        scored.append(data.get("payment", data)["transaction_id"])
                else:
                    if ieee:
                        parse(IEEEScored, msg.value())
                        outcome = "applied"
                    else:
                        outcome = features.handle(msg)
                    tid = data["source_transaction_id" if ieee else "transaction_id"]
                    received.append((tid, data["event_id"]))
                    finished[tid] = now()
                return outcome

        stages = {"score": cfg.topic_ingested, "sink": cfg.topic_scored}

        def run_stage(name):
            if name == "score" and args.hold:
                stop.wait(args.hold)
            gid = group + "." + name
            c = consumer(BROKER, cfg, gid, gid)
            c.subscribe([stages[name]])
            dlq = DeadLetterPublisher(producer(BROKER, cfg, gid+"-dlq"), cfg.topic_dlq, name, gid)
            return ConsumerRunner(c, Stage(name), dlq, cfg, stop=stop).run()

        def publish():
            while not stop:
                if not relay.publish_batch()["published"]:
                    stop.wait(cfg.relay_poll_interval_s)

        def sample():
            lag = {name: group_lag(BROKER, group+"."+name, topic, timeout_s=5)
                   for name, topic in stages.items()}
            pending, age = relay.backlog()
            samples.append(dict(t=round(now()-start, 2), sent=len(sent), completed=len(finished),
                                pending=pending, oldest_s=round(age, 3),
                                **{k: [p["lag"] for _, p in sorted(v["partitions"].items())] for k, v in lag.items()}))

        def send():
            with (work / "bodies.jsonl").open(encoding="utf8") as f:
                for index, line in enumerate(f):
                    if stop or sampler.guard.tripped:
                        break
                    body = json.loads(line)
                    tid = body["transaction_id"]
                    if tid in sent:
                        raise ValueError("Duplicate input")
                    due = start + index / args.rate
                    while now() < due and not stop:
                        inputs.poll(max(0, min(.01, due-now())))
                    if stop or sampler.guard.tripped:
                        break
                    event = dict(schema_version=1, event_id=uuid4().hex)
                    if ieee:
                        event.update(payment=body, generated_at_ms=time.time_ns()//1000000)
                        key = event_key(body["scenario_id"], tid)
                    else:
                        event.update(body)
                        key = body["dest_account_id"]
                    sent[tid] = now()
                    inputs.produce(cfg.topic_ingested, key=key.encode(), value=dumps(event),
                                   on_delivery=lambda err, msg, t=tid: ack.update({t: now()}) if not err else None)
                    inputs.poll(0)
            if inputs.flush(10):
                raise RuntimeError("Unacknowledged producer queue")

        before = None if ieee else scrape("/v1/score")
        pool = resources.enter_context(ThreadPoolExecutor(max_workers=4))
        workers = [pool.submit(run_stage, name) for name in stages] + [pool.submit(publish)]
        try:
            start = now()
            sender = pool.submit(send)
            deadline = start + args.seconds + args.drain
            while not sampler.guard.tripped and now() < deadline:
                for future in workers:
                    if future.done():
                        future.result()
                        raise RuntimeError("Unexpected stage exit")
                if sender.done():
                    sender.result()
                sample()
                if sender.done() and len(finished) == len(sent) and not samples[-1]["pending"]:
                    break
                time.sleep(1)
        finally:
            stop.set()
        sender.result()
        result["counts"] = [w.result() for w in workers[:2]]
        workers[2].result()
        sample()
        if not sampler.guard.tripped:
            result["api_stages"] = (ieee_stages(stack, stack.tag) if ieee else
                                    stage_quantiles(before, scrape("/v1/score")))
        result["checks"] = reconcile(engine, stack.tag, ieee, sent, ack.keys(), scored, received)
        result["latency_ms"] = dict(broker_callback=latency(ack[k]-sent[k] for k in ack),
                                    worker_http=latency(service), end_to_end=latency(finished[k]-sent[k] for k in finished))
        end = max(finished.values(), default=now())
        result["peak"] = {k: max(sum(row[k]) for row in samples) for k in stages}
        result["peak"].update({k: max(row[k] for row in samples) for k in ("pending", "oldest_s")})
        result["completed_in_window"] = sum(t <= start + args.seconds for t in finished.values())
        result["send_span_s"] = round(max(sent.values(), default=start)-start, 3)
        result["drain_s"] = round(max(0, end-start-args.seconds), 3)
        result["throughput"] = (round(len(finished)/max(args.seconds, end-start), 3)
                                if len(sent) == args.seconds*args.rate and len(finished) == len(sent) else None)
        result["complete"] = (len(sent) == args.seconds*args.rate and
                              all(v["ok"] for v in result["checks"].values()) and
                              all(c == {"applied": len(sent)} for c in result["counts"]) and
                              not sum(samples[-1]["score"] + samples[-1]["sink"]) and not samples[-1]["pending"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dataset", choices=["paysim", "ieee"])
    parser.add_argument("--rate", type=int, default=5)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--hold", type=int, default=0, help="Delay scoring worker startup in seconds")
    parser.add_argument("--drain", type=int, default=60)
    args = parser.parse_args()
    if not (1 <= args.rate <= 25 and 1 <= args.seconds <= 600 and 1 <= args.drain <= 300):
        parser.error("Use 1-25 events/s, 1-600 seconds and 1-300 seconds to drain")
    if not 0 <= args.hold < args.seconds:
        parser.error("Worker hold must be shorter than the send window")
    cfg = environment.load_config()
    tag = uuid4().hex[:12]
    work = PROJECT_ROOT / "logs/loadtest" / tag
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = PROJECT_ROOT / "reports/phase_9/9_6_streaming" / f"{stamp}-{args.dataset}-{tag}"
    out.mkdir(parents=True)
    result = dict(vars(args), complete=False, tag=tag, start=environment.machine())
    try:
        if not environment.verdict(result["start"]["ram_available_mb"], cfg)["may_start"]:
            result["stop"] = "Insufficient RAM before preparation"
            return 2
        subprocess.run([sys.executable, "-m", "loadtest.prepare", "--workload", args.dataset, "--tag", tag,
                        "--count", str(args.rate*args.seconds), "--work", str(work)], check=True)
        with Stack.load(work / "stack.json") as stack:
            (work / "stack.json").unlink()
            if stack.info["bodies"]["written"] != args.rate*args.seconds:
                raise RuntimeError("Input data shorter than requested workload")
            if not stack.ieee and not stack.redis_url:
                raise RuntimeError("PaySim streaming requires isolated Redis")
            stack.start_api(work)
            result["ready_mb"] = round(psutil.virtual_memory().available/2**20)
            if not environment.verdict(result["ready_mb"], cfg)["may_start"]:
                result["stop"] = "Insufficient RAM at API readiness"
                return 2
            sampler = Sampler(SafetyGuard.from_config(cfg), {"api": stack.api.pid, "driver": os.getpid()})
            sampler.start()
            try:
                with topics(tag) as streaming:
                    pipeline(stack, streaming, work, args, sampler, result)
            finally:
                sampler.stop()
                result["resources"] = summarize_samples(sampler.samples, "api")
                result["resources"].update(driver=summarize_samples(sampler.samples, "driver").get("driver"))
                result["containers"] = sampler.container_peaks()
                if sampler.guard.tripped:
                    result.update(stop=sampler.guard.tripped, complete=False)
        return 0 if result["complete"] else 1
    except BaseException as exc:
        result.update(complete=False, error=type(exc).__name__)
        raise
    finally:
        (out / "stream.json").write_text(json.dumps(result, indent=2, default=str), encoding="utf8")
        print(out, result.get("stop"), result["complete"], flush=True)


if __name__ == "__main__":
    raise SystemExit(main())
