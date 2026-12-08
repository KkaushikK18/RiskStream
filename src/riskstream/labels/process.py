"""The simulated label process: which payments get a label, from whom, and how late.

Pure functions on DataFrames. No HTTP, no database and no clock, so every rule can be tested exactly.
See ``configs/labels.yaml`` for the assumptions and their reasons.

Randomness is a hash of ``(seed, purpose, transaction_id)``, not a random-number stream. A payment therefore gets
the same delay and the same analyst outcome whatever else is in the batch, in whatever order, in however many
runs. That is what makes resending labels idempotent and results reproducible.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
import polars as pl
from scipy.special import ndtr, ndtri

from riskstream.config import load_config, thresholds_config

DECISIONS = ("APPROVE", "REVIEW", "DECLINE")
SOURCES = ("chargeback", "analyst_review")
# Why a payment did, or did not, get a label. One value per payment.
REASONS = (
    "approved_fraud_chargeback",
    "approved_legitimate_unlabelled",
    "review_fraud_caught",
    "review_fraud_missed_chargeback",
    "review_legitimate_confirmed",
    "declined_outcome_unobserved",
)
_TWO53 = float(2**53)


@dataclass(frozen=True)
class DelayProfile:
    """Truncated lognormal delay, in hours."""

    median_hours: float
    sigma: float
    min_hours: float
    max_hours: float

    def __post_init__(self) -> None:
        if not (0 < self.min_hours < self.median_hours < self.max_hours):
            raise ValueError(f"need 0 < min < median < max hours, got {self}")
        if self.sigma <= 0:
            raise ValueError(f"sigma must be positive, got {self.sigma}")

    def sample(self, u: np.ndarray) -> np.ndarray:
        """Inverse-CDF sample of the lognormal truncated to [min, max], from uniforms ``u`` in (0, 1)."""
        mu = np.log(self.median_hours)
        lo = ndtr((np.log(self.min_hours) - mu) / self.sigma)
        hi = ndtr((np.log(self.max_hours) - mu) / self.sigma)
        z = ndtri(lo + np.asarray(u, dtype=np.float64) * (hi - lo))
        return np.clip(np.exp(mu + self.sigma * z), self.min_hours, self.max_hours)


@dataclass(frozen=True)
class LabelConfig:
    seed: int
    chargeback: DelayProfile
    analyst_review: DelayProfile
    dataset: str

    @classmethod
    def load(cls, dataset: str, overrides: dict[str, Any] | None = None) -> LabelConfig:
        cfg = load_config("labels") | (overrides or {})
        if dataset not in cfg["profile"]:
            raise ValueError(f"No label profile for dataset '{dataset}'. Known: {sorted(cfg['profile'])}")
        profile = cfg["profile"][dataset]
        return cls(
            seed=int(cfg["seed"]),
            chargeback=DelayProfile(**cfg["delays"]["chargeback"][profile]),
            analyst_review=DelayProfile(**cfg["delays"]["analyst_review"][profile]),
            dataset=dataset,
        )


def review_catch_rate(dataset: str) -> float:
    """Share of reviewed fraud the analysts stop: the cost policy's assumption, so the two stay consistent."""
    rate = float(thresholds_config(dataset)["cost_matrix"]["review_fraud_catch_rate"])
    if not 0.0 <= rate <= 1.0:
        raise ValueError(f"review_fraud_catch_rate must be in [0, 1], got {rate}")
    return rate


def uniform(transaction_ids: list[str] | np.ndarray, seed: int, purpose: str) -> np.ndarray:
    """A stable uniform in (0, 1) per transaction id, from ``blake2b(seed:purpose:id)``."""
    out = np.empty(len(transaction_ids), dtype=np.float64)
    prefix = f"{seed}:{purpose}:".encode()
    for i, tid in enumerate(transaction_ids):
        h = hashlib.blake2b(prefix + str(tid).encode(), digest_size=8).digest()
        out[i] = ((int.from_bytes(h, "big") >> 11) + 0.5) / _TWO53
    return out


def plan_labels(payments: pl.DataFrame, cfg: LabelConfig, catch_rate: float | None = None) -> pl.DataFrame:
    """The label every payment will eventually get (or the reason it gets none).

    ``payments`` needs ``transaction_id``, ``event_time`` (datetime, UTC), ``decision`` (APPROVE, REVIEW or
    DECLINE) and ``is_fraud`` (the true outcome). Returns one row per payment, same order, with:

    * ``reason``: one of ``REASONS``
    * ``label_is_fraud``, ``source``, ``delay_hours``, ``label_time``: null when the payment is never labelled
    """
    need = {"transaction_id", "event_time", "decision", "is_fraud"}
    missing = need - set(payments.columns)
    if missing:
        raise ValueError(f"payments is missing columns {sorted(missing)}")
    bad = set(payments["decision"].unique().to_list()) - set(DECISIONS)
    if bad:
        raise ValueError(f"unknown decisions {sorted(bad)}")
    if payments["transaction_id"].n_unique() != len(payments):
        raise ValueError("transaction_id must be unique")
    if payments.select(pl.col("is_fraud").is_null().any()).item():
        raise ValueError("is_fraud must not be null")
    rate = review_catch_rate(cfg.dataset) if catch_rate is None else catch_rate
    if not 0.0 <= rate <= 1.0:
        raise ValueError(f"catch_rate must be in [0, 1], got {rate}")

    ids = payments["transaction_id"].to_list()
    n = len(ids)
    fraud = payments["is_fraud"].cast(pl.Boolean).to_numpy()
    decision = payments["decision"].to_numpy()
    u_delay = uniform(ids, cfg.seed, "delay")
    u_catch = uniform(ids, cfg.seed, "analyst_catch")
    chargeback_h = cfg.chargeback.sample(u_delay)
    analyst_h = cfg.analyst_review.sample(u_delay)

    approve, review = decision == "APPROVE", decision == "REVIEW"
    caught = review & fraud & (u_catch < rate)
    missed = review & fraud & ~caught
    reason = np.full(n, "declined_outcome_unobserved", dtype=object)
    reason[approve & fraud] = "approved_fraud_chargeback"
    reason[approve & ~fraud] = "approved_legitimate_unlabelled"
    reason[caught] = "review_fraud_caught"
    reason[missed] = "review_fraud_missed_chargeback"
    reason[review & ~fraud] = "review_legitimate_confirmed"

    label_is_fraud = np.full(n, None, dtype=object)
    source = np.full(n, None, dtype=object)
    delay = np.full(n, np.nan)
    by_chargeback = (approve & fraud) | missed
    by_analyst = caught | (review & ~fraud)
    label_is_fraud[by_chargeback | by_analyst] = False
    label_is_fraud[by_chargeback | caught] = True
    source[by_chargeback], delay[by_chargeback] = "chargeback", chargeback_h[by_chargeback]
    source[by_analyst], delay[by_analyst] = "analyst_review", analyst_h[by_analyst]

    out = pl.DataFrame({
        "transaction_id": ids,
        "reason": pl.Series(reason.tolist(), dtype=pl.String),
        "label_is_fraud": pl.Series(label_is_fraud.tolist(), dtype=pl.Boolean),
        "source": pl.Series(source.tolist(), dtype=pl.String),
        "delay_hours": pl.Series(delay.tolist(), dtype=pl.Float64).fill_nan(None),
    })
    event_time = payments["event_time"]
    out = out.with_columns(
        (event_time + pl.duration(microseconds=(pl.col("delay_hours") * 3_600_000_000).round(0).cast(pl.Int64)))
        .alias("label_time")
    )
    return out


def due_by(plan: pl.DataFrame, as_of: datetime) -> pl.DataFrame:
    """Labels whose outcome is known at simulated time ``as_of`` (``label_time <= as_of``)."""
    return plan.filter(pl.col("label_time").is_not_null() & (pl.col("label_time") <= as_of))


def summarize(plan: pl.DataFrame, as_of: datetime | None = None) -> dict[str, Any]:
    """Counts by reason and source, delay statistics, and how many labels are due at ``as_of``."""
    labelled = plan.filter(pl.col("label_time").is_not_null())
    out: dict[str, Any] = {
        "payments": len(plan),
        "by_reason": {r: int((plan["reason"] == r).sum()) for r in REASONS},
        "labelled_eventually": len(labelled),
        "by_source": {s: int((labelled["source"] == s).sum()) for s in SOURCES},
    }
    if len(labelled):
        d = labelled["delay_hours"]
        out["delay_hours"] = {"min": float(d.min()), "median": float(d.median()), "p90": float(d.quantile(0.9)),
                              "max": float(d.max())}
    if as_of is not None:
        due = due_by(plan, as_of)
        out["as_of"] = as_of.isoformat()
        out["due_at_as_of"] = len(due)
        out["not_yet_known_at_as_of"] = len(labelled) - len(due)
    return out
