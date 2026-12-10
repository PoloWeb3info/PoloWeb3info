"""Resource-aware schedule policy — candle close / interval / event only.

Hard rule: do NOT recompute full analysis on every market tick.
"""

from __future__ import annotations

import time
from dataclasses import dataclass


# Binance interval → seconds
INTERVAL_SECONDS: dict[str, int] = {
    "1m": 60,
    "3m": 180,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "2h": 7200,
    "4h": 14400,
    "1d": 86400,
}


@dataclass(frozen=True)
class SchedulePolicy:
    """Intervals tuned for a 2 vCPU / ~2GB droplet."""

    primary_timeframe: str = "15m"
    scan_interval_sec: int = 90
    futures_intel_interval_sec: int = 120
    position_mark_interval_sec: int = 15
    audit_flush_interval_sec: int = 30
    candle_close_grace_sec: int = 3

    def tf_seconds(self) -> int:
        return INTERVAL_SECONDS.get(self.primary_timeframe, 900)

    def seconds_to_next_candle_close(self, now: float | None = None) -> float:
        now = now if now is not None else time.time()
        period = self.tf_seconds()
        elapsed = now % period
        remain = period - elapsed
        return remain + self.candle_close_grace_sec

    def is_near_candle_close(self, now: float | None = None, window: float = 8.0) -> bool:
        """True in the short window just after a candle boundary (+ grace)."""
        now = now if now is not None else time.time()
        period = self.tf_seconds()
        # distance past last boundary
        past = (now - self.candle_close_grace_sec) % period
        return past < window

    def due(self, last_ts: float | None, interval_sec: float, now: float | None = None) -> bool:
        now = now if now is not None else time.time()
        if last_ts is None:
            return True
        return (now - last_ts) >= interval_sec
