"""Write request bodies for Locust as JSON Lines, before Locust starts.

Locust runs on gevent, which patches threads and sockets, so it must not import Polars or the model. This module
runs in the orchestrator instead and writes exactly the bodies the API will receive:

* PaySim: real test-period payments (steps 670+), in event order, with real account ids so the history features
  are genuine. Only the transaction id is rewritten (`lt<tag>_<original>`) so every run is new to the API.
* IEEE-CIS: canonical replay rows from the validation (or test) split, exactly as the replay producer sends them,
  under a per-run scenario id.

The files contain Kaggle and PaySim data, so they go under logs/ (git-ignored), never reports/.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

PAYSIM_FIRST_TEST_STEP = 670


def paysim_id(tag: str, original: str) -> str:
    tid = f"lt{tag}_{original}"
    if len(tid) > 64:
        raise ValueError("transaction id longer than 64 characters")
    return tid


def write_paysim(path: Path, tag: str, count: int, *, first_step: int = PAYSIM_FIRST_TEST_STEP) -> int:
    import polars as pl

    from riskstream.config import AppConfig
    from riskstream.data.ingestion import load_interim

    epoch = AppConfig.load().simulation_epoch
    rows = (load_interim("paysim").filter(pl.col("step") >= first_step).sort("step", "event_seq")
            .select("transaction_id", "step", "type", "amount", "orig_id", "orig_balance_before", "dest_id", "dest_type")
            .head(count).collect())
    with path.open("w", encoding="utf-8") as f:
        for r in rows.iter_rows(named=True):
            body = {"transaction_id": paysim_id(tag, r["transaction_id"]),
                    "timestamp": (epoch + timedelta(hours=r["step"] - 1)).isoformat().replace("+00:00", "Z"),
                    "type": r["type"], "amount": r["amount"], "orig_account_id": r["orig_id"],
                    "orig_balance_before": r["orig_balance_before"], "dest_account_id": r["dest_id"],
                    "dest_type": r["dest_type"]}
            f.write(json.dumps(body, separators=(",", ":")) + "\n")
    return len(rows)


def ieee_scenario(tag: str) -> str:
    return f"lt{tag}_ieee"


def write_ieee(path: Path, tag: str, count: int, *, split: str = "val", offset: int = 0) -> int:
    from riskstream.streaming.ieee_replay import payments

    n = 0
    with path.open("w", encoding="utf-8") as f:
        for p in payments(ieee_scenario(tag), split, offset, count):
            f.write(json.dumps(p.model_dump(mode="json"), separators=(",", ":")) + "\n")
            n += 1
    return n
