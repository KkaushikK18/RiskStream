"""Publish allowlisted historical IEEE-CIS payments, with broker delivery accounting."""

import json
import math
import time
import uuid
from collections.abc import Iterable, Iterator
from typing import Any

import polars as pl

from riskstream.api.schemas.scoring import IEEEReplayRequest
from riskstream.features.ieee_cis import IEEERegistry, features_dir
from riskstream.features.ieee_online import IEEEOnlineFeatures
from riskstream.monitoring import stream_metrics
from riskstream.storage.repositories.ieee_replay import event_key
from riskstream.streaming.replay import Pacer
from riskstream.streaming.schemas import SCHEMA_VERSION, TOPIC_IEEE_INGESTED, IEEEIngested, dumps


def payments(scenario: str, split: str, offset: int, limit: int) -> Iterable[IEEEReplayRequest]:
    """The canonical split is ordered by event seconds and sequence at ingestion."""
    if split not in ("val", "test") or offset < 0 or limit < 1:
        raise ValueError("Expected val or test, nonnegative offset and positive limit")
    directory = features_dir()
    registry = IEEERegistry.load(directory)
    pipeline = IEEEOnlineFeatures(registry, json.loads((directory / "encoders.json").read_bytes()))
    source = pl.scan_parquet(directory.parent.parent / "splits" / f"{split}.parquet")
    selected = source.select("transaction_id", *pipeline.input_names).slice(offset, limit)
    for chunk in selected.collect_batches(chunk_size=1024):
        for row in chunk.iter_rows(named=True):
            yield IEEEReplayRequest(scenario_id=scenario, transaction_id=row.pop("transaction_id"), fields=row)


def publish(payments: Iterable[IEEEReplayRequest], producer: Any, rate: float | None,
            topic: str = TOPIC_IEEE_INGESTED, *, event_ids: Iterator[str] | None = None) -> dict:
    if rate is not None and (not math.isfinite(rate) or rate <= 0):
        raise ValueError("Replay rate must be positive and finite")
    sent = acknowledged = 0
    failure = None

    def delivered(error, message):
        nonlocal acknowledged, failure
        if error is not None:
            failure = str(error)
        else:
            acknowledged += 1
            stream_metrics.REPLAY_PUBLISHED.inc()

    pacer = None
    start = time.perf_counter()
    try:
        for payment in payments:
            if pacer is None:
                pacer = Pacer(rate)
            pacer.wait()
            event_id = next(event_ids) if event_ids is not None else uuid.uuid4().hex
            event = IEEEIngested(event_id=event_id, schema_version=SCHEMA_VERSION, payment=payment,
                                 generated_at_ms=time.time_ns() // 1_000_000)
            key = event_key(payment.scenario_id, payment.transaction_id).encode()
            payload = dumps(event.model_dump())
            while failure is None:
                try:
                    producer.produce(topic, key=key, value=payload, on_delivery=delivered)
                    sent += 1
                    break
                except BufferError:
                    producer.poll(0.2)
            producer.poll(0)
            if failure:
                break
    finally:
        pending = producer.flush(30)
    if failure or pending or acknowledged != sent:
        raise RuntimeError(f"Broker acknowledged {acknowledged}/{sent} events: {failure or 'flush timeout'}")
    if not sent:
        raise ValueError("No IEEE-CIS rows in the requested range")
    return {"topic": topic, "acknowledged": acknowledged, "seconds": round(time.perf_counter() - start, 3)}
