"""Watchlist scan pacing helpers — TF-aware kline cache TTL + slim payloads."""

from __future__ import annotations

from futures_ai_bot.dashboard.hub import BotHub


def test_kline_ttl_longer_on_slow_tfs() -> None:
    assert BotHub._kline_ttl_for("1m") < BotHub._kline_ttl_for("5m")
    assert BotHub._kline_ttl_for("5m") < BotHub._kline_ttl_for("15m")
    assert BotHub._kline_ttl_for("15m") < BotHub._kline_ttl_for("1h")
    assert BotHub._kline_ttl_for("1h") >= 40.0
    assert BotHub._kline_ttl_for("1m") <= 3.0


def test_analyses_for_clients_strips_bulk() -> None:
    hub = BotHub.__new__(BotHub)
    hub.controls = type("C", (), {"symbol": "BTCUSDT"})()
    hub.analyses = {
        "BTCUSDT": {
            "symbol": "BTCUSDT",
            "status": "ok",
            "decision": {"ok": False, "reason": "vbr_waiting_break"},
            "vbr": {"markers": [{"i": i} for i in range(30)], "reason": "vbr_waiting_break"},
            "trend_lines": {"ema_a": [{"t": i} for i in range(50)], "ema_b": []},
            "bulk": "x" * 2000,
        },
        "ETHUSDT": {
            "symbol": "ETHUSDT",
            "status": "ok",
            "decision": {"ok": False, "reason": "vbr_waiting_break"},
            "vbr": {"markers": [], "reason": "vbr_waiting_break"},
            "trend_lines": {"ema_a": [{"t": i} for i in range(50)], "ema_b": []},
            "bulk": "y" * 2000,
        },
    }
    out = hub.analyses_for_clients()
    assert "bulk" not in out["BTCUSDT"]
    assert "bulk" not in out["ETHUSDT"]
    assert len(out["BTCUSDT"]["vbr"]["markers"]) == 12
    assert len(out["BTCUSDT"]["trend_lines"]["ema_a"]) <= 3
    assert out["ETHUSDT"]["trend_lines"]["ema_a"] == []
