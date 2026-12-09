"""Watchlist scan pacing helpers — TF-aware kline cache TTL."""

from __future__ import annotations

from futures_ai_bot.dashboard.hub import BotHub


def test_kline_ttl_longer_on_slow_tfs() -> None:
    assert BotHub._kline_ttl_for("1m") < BotHub._kline_ttl_for("5m")
    assert BotHub._kline_ttl_for("5m") < BotHub._kline_ttl_for("15m")
    assert BotHub._kline_ttl_for("15m") < BotHub._kline_ttl_for("1h")
    assert BotHub._kline_ttl_for("1h") >= 40.0
    assert BotHub._kline_ttl_for("1m") <= 3.0
