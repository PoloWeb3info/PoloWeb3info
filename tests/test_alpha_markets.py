"""Binance Alpha program token list (live fetch when network available)."""

from __future__ import annotations

import pytest

from control_panel import alpha_markets


def test_list_alpha_tokens_live() -> None:
    tokens = alpha_markets.list_alpha_tokens(force=True, include_offline=False)
    assert len(tokens) > 10
    assert all(t["source"] == "binance_alpha" for t in tokens)
    assert all(t["symbol"].endswith("/USDT") for t in tokens)
    assert all(t["alpha_id"].startswith("ALPHA_") for t in tokens)
    # Must NOT be confused with the old ALPHA/USDT spot ticker as the only "alpha"
    bases = {t["base"] for t in tokens}
    assert "SHARE" in bases or "CLEAR" in bases or len(bases) > 50


def test_find_and_ticker() -> None:
    tokens = alpha_markets.list_alpha_tokens(force=False, include_offline=False)
    tok = tokens[0]
    found = alpha_markets.find_alpha_token(tok["symbol"])
    assert found is not None
    assert found["alpha_id"] == tok["alpha_id"]
    found2 = alpha_markets.find_alpha_token(tok["alpha_id"])
    assert found2 is not None
    price = alpha_markets.fetch_alpha_ticker_price(tok["alpha_trade_symbol"])
    assert price > 0


def test_alpha_usdt_spot_is_not_the_program() -> None:
    """ALPHA/USDT (spot BREAK) is a different product from Binance Alpha listings."""
    tokens = alpha_markets.list_alpha_tokens(include_offline=True)
    # Program tokens use alphaId ALPHA_<n>, not base ALPHA as the program itself
    assert any(t["alpha_id"].startswith("ALPHA_") for t in tokens)
