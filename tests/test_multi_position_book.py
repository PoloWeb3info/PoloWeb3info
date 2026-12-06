"""Concurrent multi-position book (up to MAX_SIMULTANEOUS_POSITIONS)."""

from __future__ import annotations

import os

from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.multi_pair import select_cycle_symbol
from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal


def _buy(symbol: str) -> TradeSignal:
    return TradeSignal(
        action="buy",
        symbol=symbol,
        confidence=0.9,
        reasons=("t",),
        allow_trade=True,
        confirmations=("a",),
        required_confirmations=1,
    )


def _risk(size: float = 20.0) -> RiskDecision:
    return RiskDecision(
        allow=True,
        reason="ok",
        equity_usdt=100.0,
        starting_capital_usdt=100.0,
        drawdown_pct=0.0,
        position_size_usdt=size,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
    )


def test_can_open_six_distinct_positions(monkeypatch) -> None:
    monkeypatch.setenv("MAX_SIMULTANEOUS_POSITIONS", "6")
    ex = ExecutionEngine(starting_capital_usdt=300.0, trading_mode="simulation")
    assert ex.max_positions == 6
    symbols = ["AAA/USDT", "BBB/USDT", "CCC/USDT", "DDD/USDT", "EEE/USDT", "FFF/USDT"]
    for i, sym in enumerate(symbols):
        out = ex.execute(_buy(sym), _risk(20.0), price=10.0 + i)
        assert out.get("executed") is True, out
    assert ex.portfolio.open_position_count() == 6
    assert set(ex.portfolio.open_symbols()) == set(symbols)
    # Seventh blocked
    blocked = ex.execute(_buy("GGG/USDT"), _risk(20.0), price=9.0)
    assert blocked.get("executed") is False
    assert ex.portfolio.open_position_count() == 6


def test_select_hunts_while_under_capacity() -> None:
    rows = [
        {
            "symbol": "ETH/USDT",
            "symbol_raw": "ETHUSDT",
            "signal_score": 90,
            "passed_filters": True,
            "tradable": True,
            "quote_volume_24h": 1e8,
        },
        {
            "symbol": "SOL/USDT",
            "symbol_raw": "SOLUSDT",
            "signal_score": 80,
            "passed_filters": True,
            "tradable": True,
            "quote_volume_24h": 1e8,
        },
    ]
    # cycle_index % 3 != 0 → hunt new while one position open
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=rows,
        open_position_symbol="ARB/USDT",
        open_position_symbols=["ARB/USDT"],
        max_open_positions=4,
        cycle_index=1,
        rotate_top_n=2,
    )
    assert out["reason"] == "rotated_scanner_hunt"
    assert out["active_symbol"] in {"ETH/USDT", "SOL/USDT"}
    assert out["active_symbol"] != "ARB/USDT"


def test_select_manages_open_at_capacity() -> None:
    out = select_cycle_symbol(
        primary_symbol="BTC/USDT",
        scanner_rows=[],
        open_position_symbol=None,
        open_position_symbols=["A/USDT", "B/USDT", "C/USDT", "D/USDT"],
        max_open_positions=4,
        cycle_index=5,
    )
    assert out["reason"] == "open_position_management"
    assert out["at_capacity"] is True
    assert out["active_symbol"] in {"A/USDT", "B/USDT", "C/USDT", "D/USDT"}
