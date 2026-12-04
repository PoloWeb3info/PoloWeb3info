"""Unit tests for markets helpers (no live network required for normalize)."""

from __future__ import annotations

import pytest

from control_panel.markets import (
    binance_to_ccxt,
    ccxt_to_binance,
    normalize_ccxt_symbol,
    suggest_grid,
)


def test_binance_to_ccxt() -> None:
    assert binance_to_ccxt("BTCUSDT") == "BTC/USDT"
    assert binance_to_ccxt("ethusdt") == "ETH/USDT"
    assert binance_to_ccxt("SOL/USDT") == "SOL/USDT"


def test_ccxt_to_binance() -> None:
    assert ccxt_to_binance("BTC/USDT") == "BTCUSDT"


def test_normalize() -> None:
    assert normalize_ccxt_symbol("eth-usdt") == "ETH/USDT"
    assert normalize_ccxt_symbol("SOLUSDT") == "SOL/USDT"


def test_suggest_grid() -> None:
    lo, hi = suggest_grid(100.0, 0.10)
    assert lo == 90.0
    assert hi == 110.0


def test_symbol_in_safe_env(tmp_path) -> None:
    from control_panel.env_file import update_env, read_safe_env

    path = tmp_path / ".env"
    path.write_text("PAPER=true\n", encoding="utf-8")
    update_env(path, {"SYMBOL": "ETH/USDT", "GRID_LOWER": "2000", "GRID_UPPER": "4000"})
    vals = read_safe_env(path)
    assert vals["SYMBOL"] == "ETH/USDT"
    with pytest.raises(ValueError):
        update_env(path, {"SYMBOL": "!!!"})
