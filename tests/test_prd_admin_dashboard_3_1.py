"""PRD Admin Panel §3.1 — Main Dashboard Account Overview."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import load_config
from spot_ta_bot.modules.account_overview import account_overview_from_portfolio
from spot_ta_bot.modules.execution import ExecutionEngine


REQUIRED_OVERVIEW_KEYS = [
    "initial_capital_usdt",
    "current_simulated_equity_usdt",
    "available_balance_usdt",
    "locked_balance_usdt",
    "active_positions",
    "total_trades",
    "total_buy_orders",
    "total_sell_orders",
]


def test_account_overview_from_empty_portfolio() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    ov = account_overview_from_portfolio(exe.portfolio)
    assert ov["initial_capital_usdt"] == 100.0
    assert ov["current_simulated_equity_usdt"] == 100.0
    assert ov["available_balance_usdt"] == 100.0
    assert ov["locked_balance_usdt"] == 0.0
    assert ov["active_positions"] == 0
    assert ov["total_trades"] == 0
    assert ov["total_buy_orders"] == 0
    assert ov["total_sell_orders"] == 0


def test_dashboard_api_account_overview_shape(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    status_path = tmp_path / "status.json"
    monkeypatch.setenv("STATUS_PATH", str(status_path))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    # refresh deps STATUS_PATH used by admin
    import spot_ta_bot.admin.deps as deps
    import spot_ta_bot.admin.panel as panel

    monkeypatch.setattr(deps, "STATUS_PATH", str(status_path))
    monkeypatch.setattr(panel, "STATUS_PATH", str(status_path))

    bot = SpotTABot(load_config())
    st = bot.tick()
    assert st.get("account_overview")
    for k in REQUIRED_OVERVIEW_KEYS:
        assert k in st["account_overview"]

    client = TestClient(app)
    r = client.get("/api/admin/dashboard/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "3.1_main_dashboard"
    for k in REQUIRED_OVERVIEW_KEYS:
        assert k in body["account_overview"]
    assert body["initial_capital"] == body["account_overview"]["initial_capital_usdt"]
    assert body["current_simulated_equity"] == body["account_overview"]["current_simulated_equity_usdt"]
    assert body["available_balance"] == body["account_overview"]["available_balance_usdt"]
    assert body["locked_balance"] == body["account_overview"]["locked_balance_usdt"]
    assert body["active_positions"] == body["account_overview"]["active_positions"]
    assert body["total_trades"] == body["account_overview"]["total_trades"]
    assert body["total_buy_orders"] == body["account_overview"]["total_buy_orders"]
    assert body["total_sell_orders"] == body["account_overview"]["total_sell_orders"]


def test_home_page_includes_account_overview_ui() -> None:
    client = TestClient(app)
    html = client.get("/").text
    assert "Account Overview" in html
    assert "Initial Capital" in html
    assert "Current Simulated Equity" in html
    assert "Available Balance" in html
    assert "Locked Balance" in html
    assert "Active Positions" in html
    assert "Total Trades" in html
    assert "Total Buy Orders" in html
    assert "Total Sell Orders" in html
