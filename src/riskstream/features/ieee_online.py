"""Stateless projection of a canonical IEEE-CIS replay event into no_behavior features."""

import math
from typing import Any

import numpy as np

from riskstream.data.adapters.ieee_cis import (
    ID_NUMERIC_COLUMNS,
    ID_STRING_COLUMNS,
    MATCH_FLAG_COLUMNS,
    SECONDS_PER_DAY,
    TX_NUMERIC_COLUMNS,
)
from riskstream.features.ieee_cis import MISSING_TOKEN, IEEERegistry


def _number(value: Any, name: str) -> float:
    if type(value) not in (int, float) or not -3.4028234663852886e38 <= value <= 3.4028234663852886e38:
        raise ValueError(f"{name} must be a finite float32-compatible number")
    return float(value)


class IEEEOnlineFeatures:
    """Build lookup tables once. Each call operates only on the supplied payment."""

    def __init__(self, registry: IEEERegistry, encoders: dict):
        self.names = tuple(registry.names("no_behavior"))
        selected = set(self.names)
        self.numeric = tuple(c for c in (*TX_NUMERIC_COLUMNS, *ID_NUMERIC_COLUMNS) if c in selected)
        self.categories = registry.config.categorical
        self.frequency_numeric = registry.config.frequency_numeric
        self.input_names = ("amount", "event_time_s", "has_identity", *self.numeric,
                            *MATCH_FLAG_COLUMNS, *self.categories)
        self._required = frozenset(self.input_names)
        self._codes = {}
        self._frequency = {}
        for name in self.categories:
            info = encoders["categorical"][name]
            self._codes[name] = {v: i for i, v in enumerate(info["vocabulary"])}
            self._frequency[name] = info["frequency"]
        self._numeric_frequency = {
            name: {int(k): v for k, v in encoders["numeric_frequency"][name].items()}
            for name in self.frequency_numeric
        }

    def transform(self, event: dict[str, Any]) -> dict[str, float]:
        """Require explicit JSON nulls. IDs, outcomes and replay metadata stay outside this map."""
        if event.keys() != self._required:
            raise ValueError("Event fields do not match the IEEE-CIS replay schema")
        amount = _number(event["amount"], "amount")
        seconds = event["event_time_s"]
        identity = event["has_identity"]
        if amount <= 0:
            raise ValueError("amount must be positive")
        if type(seconds) is not int or not SECONDS_PER_DAY <= seconds < 2**63:
            raise ValueError("Invalid event_time_s")
        if type(identity) is not int or identity not in (0, 1):
            raise ValueError("Invalid has_identity")
        if not identity and any(event[c] is not None for c in (*ID_NUMERIC_COLUMNS, *ID_STRING_COLUMNS)):
            raise ValueError("Identity fields supplied without an identity record")

        # Keep the original double precision until after log and cents are derived.
        values = {
            "amount": amount,
            "log_amount": math.log1p(amount),
            "amount_cents": round((amount % 1) * 100),
            "hour_of_day": (seconds // 3600) % 24,
            "day_of_week": (seconds // SECONDS_PER_DAY - 1) % 7,
            "has_identity": identity,
        }
        for name in self.numeric:
            value = event[name]
            values[name] = math.nan if value is None else _number(value, name)
        for name in MATCH_FLAG_COLUMNS:
            flag = event[name]
            if flag not in (None, "T", "F"):
                raise ValueError(f"Invalid match flag {name}")
            values[name] = math.nan if flag is None else float(flag == "T")
        for name in self.categories:
            key = event[name]
            if key is None:
                key = MISSING_TOKEN
            elif not isinstance(key, str):
                raise ValueError(f"Invalid category {name}")
            codes = self._codes[name]
            values[name + "_code"] = codes.get(key, len(codes))
            values[name + "_freq"] = self._frequency[name].get(key, 0.0)
        for name, table in self._numeric_frequency.items():
            key = -1.0 if event[name] is None else values[name]
            if not key.is_integer():
                raise ValueError(f"Expected integer identifier {name}")
            values[name + "_freq"] = table.get(key, 0.0)
        vector = np.array([values[name] for name in self.names], dtype=np.float32)
        return dict(zip(self.names, vector.tolist(), strict=True))
