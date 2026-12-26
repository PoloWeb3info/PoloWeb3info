"""Public Lead (Copy Trading lead portfolio) gates."""

from __future__ import annotations

import pytest

from futures_ai_bot.execution.lead_trading import (
    assert_public_lead_ready,
    lead_symbol_whitelist,
    lead_trader_status,
)


def test_lead_trader_status_true() -> None:
    def transport(method, path, params):
        assert path.endswith("/userStatus")
        return {
            "code": "000000",
            "message": "success",
            "data": {"isLeadTrader": True, "time": 1},
            "success": True,
        }

    st = lead_trader_status(api_key="k", api_secret="s", transport=transport)
    assert st["ok"] is True
    assert st["is_lead_trader"] is True


def test_lead_whitelist_symbols() -> None:
    def transport(method, path, params):
        assert path.endswith("/leadSymbol")
        return {
            "code": "000000",
            "success": True,
            "data": [
                {"symbol": "BTCUSDT", "baseAsset": "BTC"},
                {"symbol": "ETHUSDT", "baseAsset": "ETH"},
            ],
        }

    syms = lead_symbol_whitelist(api_key="k", api_secret="s", transport=transport)
    assert syms == ["BTCUSDT", "ETHUSDT"]


def test_assert_public_lead_rejects_non_lead() -> None:
    def transport(method, path, params):
        return {"code": "000000", "success": True, "data": {"isLeadTrader": False}}

    with pytest.raises(PermissionError, match="not_public_lead"):
        assert_public_lead_ready(api_key="k", api_secret="s", transport=transport)


def test_assert_public_lead_rejects_symbol_not_whitelisted() -> None:
    def transport(method, path, params):
        if path.endswith("/userStatus"):
            return {"code": "000000", "success": True, "data": {"isLeadTrader": True}}
        return {
            "code": "000000",
            "success": True,
            "data": [{"symbol": "BTCUSDT"}],
        }

    with pytest.raises(PermissionError, match="symbol_not_in_lead_whitelist"):
        assert_public_lead_ready(
            api_key="k", api_secret="s", symbol="DOGEUSDT", transport=transport
        )


def test_assert_public_lead_ok_for_whitelisted() -> None:
    def transport(method, path, params):
        if path.endswith("/userStatus"):
            return {"code": "000000", "success": True, "data": {"isLeadTrader": True}}
        return {
            "code": "000000",
            "success": True,
            "data": [{"symbol": "BTCUSDT"}, {"symbol": "ETHUSDT"}],
        }

    info = assert_public_lead_ready(
        api_key="k", api_secret="s", symbol="ethusdt", transport=transport
    )
    assert info["is_lead_trader"] is True
    assert info["symbol_ok"] is True
    assert info["whitelist_size"] == 2
