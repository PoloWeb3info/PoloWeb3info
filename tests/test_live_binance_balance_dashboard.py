"""Live Binance balance overlay on Main Dashboard (read-only; orders stay gated)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.account_overview import merge_live_binance_overview
from spot_ta_bot.modules import exchange_credentials as creds


def test_merge_live_binance_overview_overrides_sim() -> None:
    sim = {
        "initial_capital_usdt": 100.0,
        "current_simulated_equity_usdt": 100.0,
        "available_balance_usdt": 100.0,
        "locked_balance_usdt": 0.0,
        "active_positions": 0,
        "total_trades": 0,
        "total_buy_orders": 0,
        "total_sell_orders": 0,
        "currency": "USDT",
        "spot_only": True,
        "balance_source": "simulation",
    }
    live = {
        "ok": True,
        "usdt_free": 250.5,
        "usdt_locked": 10.25,
        "usdt_total": 260.75,
        "base_total": 0.01,
        "base_asset": "BTC",
        "non_zero_asset_count": 2,
        "assets": [{"asset": "USDT", "free": 250.5, "locked": 10.25, "total": 260.75}],
        "fetched_at": 1.0,
        "can_trade": True,
    }
    out = merge_live_binance_overview(sim, live, price=50000.0, symbol="BTC/USDT")
    assert out["balance_source"] == "binance_live"
    assert out["available_balance_usdt"] == 250.5
    assert out["locked_balance_usdt"] == 10.25
    assert out["current_simulated_equity_usdt"] == 760.75  # 260.75 + 0.01*50000
    assert out["live_orders_not_implied"] is True
    assert out["simulation_available_balance_usdt"] == 100.0


def test_dashboard_uses_live_balances_when_api_connected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("EXCHANGE_CREDENTIALS_PATH", str(tmp_path / "creds.json"))
    monkeypatch.setenv("EXCHANGE_CREDENTIALS_KEY", "test-live-balance-key")
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    (tmp_path / "status.json").write_text(
        '{"trading_mode":"simulation","symbol":"BTC/USDT","price":50000,"cycle":1,"account_overview":{"initial_capital_usdt":100,"current_simulated_equity_usdt":100,"available_balance_usdt":100,"locked_balance_usdt":0,"active_positions":0,"total_trades":0,"total_buy_orders":0,"total_sell_orders":0,"currency":"USDT","spot_only":true}}',
        encoding="utf-8",
    )
    creds.store_credentials(api_name="Bot", api_key="ABCDEFGH1234WXYZ", api_secret="secret-secret")

    def fake_live(**kwargs):
        return {
            "ok": True,
            "balance_source": "binance_live",
            "usdt_free": 321.0,
            "usdt_locked": 4.0,
            "usdt_total": 325.0,
            "quote_free": 321.0,
            "quote_locked": 4.0,
            "quote_total": 325.0,
            "base_asset": "BTC",
            "base_total": 0.0,
            "non_zero_asset_count": 1,
            "assets": [{"asset": "USDT", "free": 321.0, "locked": 4.0, "total": 325.0}],
            "can_trade": True,
            "fetched_at": 1.0,
        }

    monkeypatch.setattr(creds, "fetch_live_spot_balances", fake_live)
    monkeypatch.setattr(creds, "credentials_present", lambda: True)

    import spot_ta_bot.admin.deps as deps
    import spot_ta_bot.admin.modules.dashboard as dash

    monkeypatch.setattr(deps, "STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setattr(dash, "credentials_present", lambda: True)
    monkeypatch.setattr(dash, "fetch_live_spot_balances", fake_live)

    client = TestClient(app)
    r = client.get("/api/admin/dashboard/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["balance_source"] == "binance_live"
    assert body["available_balance"] == 321.0
    assert body["locked_balance"] == 4.0
    assert body["account_overview"]["balance_source"] == "binance_live"
    assert body["live_orders_allowed"] is False
    assert "Binance" in (body.get("note") or "")


def test_live_balances_endpoint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    (tmp_path / "status.json").write_text('{"symbol":"ETH/USDT","price":3000}', encoding="utf-8")

    def fake_live(**kwargs):
        assert kwargs.get("base_asset") == "ETH"
        return {"ok": True, "usdt_free": 10.0, "usdt_locked": 0.0, "usdt_total": 10.0, "assets": []}

    monkeypatch.setattr(creds, "fetch_live_spot_balances", fake_live)
    import spot_ta_bot.admin.deps as deps

    monkeypatch.setattr(deps, "STATUS_PATH", str(tmp_path / "status.json"))
    client = TestClient(app)
    r = client.get("/api/admin/exchange-api/live-balances", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    assert r.json()["ok"] is True
    assert r.json()["usdt_free"] == 10.0
    assert r.json()["live_orders_allowed"] is False
