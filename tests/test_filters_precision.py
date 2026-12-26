"""Qty/price filter helpers and signed num formatting."""

from __future__ import annotations

from futures_ai_bot.market_data.binance_futures_signed import BinanceFuturesSignedClient
from futures_ai_bot.market_data.filters import round_to_step, symbol_filters


def test_round_to_tick_btc_style() -> None:
    assert round_to_step(91234.56789, 0.1, mode="round") == 91234.6
    assert round_to_step(91234.54, 0.1, mode="round") == 91234.5
    assert round_to_step(0.0024, 0.001, mode="ceil") == 0.003
    assert round_to_step(0.0024, 0.001, mode="floor") == 0.002


def test_symbol_filters_defaults() -> None:
    f = symbol_filters({"symbols": []}, "BTCUSDT")
    assert f["tick_size"] > 0
    assert f["step_size"] > 0


def test_num_str_no_sci() -> None:
    assert BinanceFuturesSignedClient._num_str(91234.6) == "91234.6"
    assert BinanceFuturesSignedClient._num_str(0.002) == "0.002"
    assert "e" not in BinanceFuturesSignedClient._num_str(0.0000001).lower()
