"""The stop rule every measured Phase 9 run obeys (configs/load.yaml, `safety`).

A run stops and reports resource exhaustion when
* available RAM stays below `min_available_mb` for `low_memory_samples` consecutive samples, or
* the machine pages persistently: hard page-ins averaged over `page_in_window_s` exceed `max_page_in_per_s`, or
* the machine pages severely: hard page-ins averaged over `burst_window_s` exceed `burst_page_in_per_s`, or
* (backstop) pagefile use grows more than `max_swap_growth_mb` above its value at the start of the run.
The guard is pure so it can be tested without a machine under pressure.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


@dataclass
class SafetyGuard:
    min_available_mb: float
    low_memory_samples: int
    max_swap_growth_mb: float
    max_page_in_per_s: float | None = None
    page_in_window_s: int = 60
    burst_page_in_per_s: float | None = None
    burst_window_s: int = 10
    swap_at_start_mb: float | None = None
    _low_streak: int = 0
    tripped: str | None = None
    _page_ins: deque = field(default_factory=deque)

    @classmethod
    def from_config(cls, cfg: dict) -> SafetyGuard:
        s = cfg["safety"]
        return cls(float(s["min_available_mb"]), int(s["low_memory_samples"]), float(s["max_swap_growth_mb"]),
                   s.get("max_page_in_per_s"), int(s.get("page_in_window_s", 60)),
                   s.get("burst_page_in_per_s"), int(s.get("burst_window_s", 10)))

    def _mean(self, window: int) -> float | None:
        if len(self._page_ins) < window:
            return None
        recent = list(self._page_ins)[-window:]
        return sum(recent) / window

    def check(self, available_mb: float, swap_used_mb: float, page_in_per_s: float | None = None) -> str | None:
        """Feed one sample. Returns the stop reason once tripped (and keeps returning it)."""
        if self.tripped:
            return self.tripped
        if self.swap_at_start_mb is None:
            self.swap_at_start_mb = swap_used_mb
        self._low_streak = self._low_streak + 1 if available_mb < self.min_available_mb else 0
        growth = swap_used_mb - self.swap_at_start_mb
        if page_in_per_s is not None:
            self._page_ins.append(page_in_per_s)
            while len(self._page_ins) > max(self.page_in_window_s, self.burst_window_s):
                self._page_ins.popleft()
        sustained = self._mean(self.page_in_window_s) if self.max_page_in_per_s is not None else None
        burst = self._mean(self.burst_window_s) if self.burst_page_in_per_s is not None else None
        if self._low_streak >= self.low_memory_samples:
            self.tripped = (f"resource exhaustion: available RAM below {self.min_available_mb:g} MB for "
                            f"{self._low_streak} consecutive samples ({available_mb:.0f} MB now)")
        elif sustained is not None and sustained > self.max_page_in_per_s:
            self.tripped = (f"resource exhaustion: paging at {sustained:.0f} pages/s averaged over "
                            f"{self.page_in_window_s} s (limit {self.max_page_in_per_s:g})")
        elif burst is not None and burst > self.burst_page_in_per_s:
            self.tripped = (f"resource exhaustion: paging burst of {burst:.0f} pages/s averaged over "
                            f"{self.burst_window_s} s (limit {self.burst_page_in_per_s:g})")
        elif growth > self.max_swap_growth_mb:
            self.tripped = (f"resource exhaustion: pagefile use grew {growth:.0f} MB during the run "
                            f"(limit {self.max_swap_growth_mb:g} MB)")
        return self.tripped
