"""Signal freshness gate — place instantly or miss; never trade stale signals.

A buy signal episode is keyed by (symbol, strategy_id, candle_close_ts).
The first time the bot sees an active buy for that key, a clock starts.
If placement has not happened within SIGNAL_MAX_AGE_SEC (default 60),
new entries are blocked until the next candle/episode.
"""

from __future__ import annotations

import os
import time
from typing import Any

# In-process first-seen clock per signal episode.
_FIRST_SEEN: dict[str, float] = {}


def max_signal_age_sec() -> float:
    try:
        return max(1.0, float(os.getenv("SIGNAL_MAX_AGE_SEC") or 60.0))
    except ValueError:
        return 60.0


def _key(symbol: str, strategy_id: str, candle_close_ts: int | float | None) -> str:
    sym = str(symbol or "").upper().replace("/", "").replace("-", "")
    sid = str(strategy_id or "unknown")
    cts = int(candle_close_ts or 0)
    return f"{sym}|{sid}|{cts}"


def clear_signal_episode(symbol: str, strategy_id: str, candle_close_ts: int | float | None = 0) -> None:
    _FIRST_SEEN.pop(_key(symbol, strategy_id, candle_close_ts), None)


def reset_signal_freshness_for_tests() -> None:
    _FIRST_SEEN.clear()


def evaluate_signal_freshness(
    *,
    symbol: str,
    strategy_id: str = "",
    candle_close_ts: int | float | None = 0,
    is_active_buy: bool,
    now: float | None = None,
    max_age_sec: float | None = None,
) -> dict[str, Any]:
    """Return freshness verdict for an active buy signal.

    When ``is_active_buy`` is False, the episode clock is cleared and the
    result reports fresh=False with reason ``no_active_buy``.
    """
    now_ts = float(now if now is not None else time.time())
    limit = float(max_age_sec if max_age_sec is not None else max_signal_age_sec())
    key = _key(symbol, strategy_id, candle_close_ts)

    if not is_active_buy:
        _FIRST_SEEN.pop(key, None)
        return {
            "fresh": False,
            "active": False,
            "age_sec": 0.0,
            "max_age_sec": limit,
            "signal_generated_at": None,
            "key": key,
            "reason": "no_active_buy",
            "allow_place": False,
        }

    generated_at = _FIRST_SEEN.get(key)
    if generated_at is None:
        generated_at = now_ts
        _FIRST_SEEN[key] = generated_at

    age = max(0.0, now_ts - float(generated_at))
    fresh = age <= limit
    return {
        "fresh": fresh,
        "active": True,
        "age_sec": round(age, 3),
        "max_age_sec": limit,
        "signal_generated_at": float(generated_at),
        "key": key,
        "reason": "ok" if fresh else f"signal_too_old:{age:.1f}s>{limit:.0f}s",
        "allow_place": fresh,
    }
