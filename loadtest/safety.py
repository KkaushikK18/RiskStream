"""The stop rule every measured Phase 9 run obeys (configs/load.yaml, `safety`).

A run stops and reports resource exhaustion when available RAM stays below `min_available_mb` for
`low_memory_samples` consecutive samples, or when pagefile use grows more than `max_swap_growth_mb` above its
value at the start of the run. The guard is pure so it can be tested without a machine under pressure.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class SafetyGuard:
    min_available_mb: float
    low_memory_samples: int
    max_swap_growth_mb: float
    swap_at_start_mb: float | None = None
    _low_streak: int = 0
    tripped: str | None = None
    history: list[dict] = field(default_factory=list)

    @classmethod
    def from_config(cls, cfg: dict) -> SafetyGuard:
        s = cfg["safety"]
        return cls(float(s["min_available_mb"]), int(s["low_memory_samples"]), float(s["max_swap_growth_mb"]))

    def check(self, available_mb: float, swap_used_mb: float) -> str | None:
        """Feed one sample. Returns the stop reason once tripped (and keeps returning it)."""
        if self.tripped:
            return self.tripped
        if self.swap_at_start_mb is None:
            self.swap_at_start_mb = swap_used_mb
        self._low_streak = self._low_streak + 1 if available_mb < self.min_available_mb else 0
        growth = swap_used_mb - self.swap_at_start_mb
        if self._low_streak >= self.low_memory_samples:
            self.tripped = (f"resource exhaustion: available RAM below {self.min_available_mb:g} MB for "
                            f"{self._low_streak} consecutive samples ({available_mb:.0f} MB now)")
        elif growth > self.max_swap_growth_mb:
            self.tripped = (f"resource exhaustion: pagefile use grew {growth:.0f} MB during the run "
                            f"(limit {self.max_swap_growth_mb:g} MB)")
        return self.tripped
