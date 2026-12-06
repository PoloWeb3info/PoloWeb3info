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
from spot_ta_bot.modules.performance_metrics import performance_from_portfolio
from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal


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

REQUIRED_PERF_KEYS = [
    "total_realized_net_pnl_usdt",
    "unrealized_pnl_usdt",
    "daily_pnl_usdt",
    "weekly_pnl_usdt",
    "monthly_pnl_usdt",
    "total_trading_fees_usdt",
    "win_rate",
    "profit_factor_display",
    "maximum_drawdown_pct",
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


def test_performance_from_round_trip() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    buy = TradeSignal(
        action="buy",
        symbol="BTC/USDT",
        confidence=0.9,
        reasons=("t",),
        allow_trade=True,
        confirmations=("a", "b", "c"),
        required_confirmations=3,
    )
    risk = RiskDecision(
        allow=True,
        reason="risk_ok",
        equity_usdt=100.0,
        starting_capital_usdt=100.0,
        drawdown_pct=0.0,
        position_size_usdt=25.0,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
    )
    assert exe.execute(buy, risk, price=100.0)["executed"] is True
    exe.mark(101.0)
    mid = performance_from_portfolio(exe.portfolio)
    assert mid["unrealized_pnl_usdt"] > 0
    assert mid["total_trading_fees_usdt"] > 0
    sell = TradeSignal(
        action="sell",
        symbol="BTC/USDT",
        confidence=0.9,
        reasons=("t",),
        allow_trade=True,
        confirmations=("a", "b", "c"),
        required_confirmations=3,
    )
    assert exe.execute(sell, risk, price=102.0)["executed"] is True
    perf = performance_from_portfolio(exe.portfolio)
    assert perf["total_realized_net_pnl_usdt"] != 0.0 or perf["total_trading_fees_usdt"] > 0
    assert perf["unrealized_pnl_usdt"] == 0.0
    assert perf["daily_pnl_usdt"] == perf["total_realized_net_pnl_usdt"]
    assert perf["win_rate"] in {0.0, 1.0}
    assert perf["maximum_drawdown_pct"] >= 0.0
    for k in REQUIRED_PERF_KEYS:
        assert k in perf


def test_dashboard_api_includes_performance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    status_path = tmp_path / "status.json"
    monkeypatch.setenv("STATUS_PATH", str(status_path))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    import spot_ta_bot.admin.deps as deps
    import spot_ta_bot.admin.panel as panel

    monkeypatch.setattr(deps, "STATUS_PATH", str(status_path))
    monkeypatch.setattr(panel, "STATUS_PATH", str(status_path))
    bot = SpotTABot(load_config())
    st = bot.tick()
    assert st.get("performance")
    for k in REQUIRED_PERF_KEYS:
        assert k in st["performance"]
    client = TestClient(app)
    body = client.get("/api/admin/dashboard/", headers={"X-Admin-Password": "change-me"}).json()
    assert body["ok"] is True
    for k in REQUIRED_PERF_KEYS:
        assert k in body["performance"]
    assert body["total_realized_net_pnl"] == body["performance"]["total_realized_net_pnl_usdt"]
    assert body["unrealized_pnl"] == body["performance"]["unrealized_pnl_usdt"]
    assert body["daily_pnl"] == body["performance"]["daily_pnl_usdt"]
    assert body["weekly_pnl"] == body["performance"]["weekly_pnl_usdt"]
    assert body["monthly_pnl"] == body["performance"]["monthly_pnl_usdt"]
    assert body["total_trading_fees"] == body["performance"]["total_trading_fees_usdt"]
    assert body["win_rate_pct"] == body["performance"]["win_rate_pct"]
    assert body["maximum_drawdown"] == body["performance"]["maximum_drawdown_pct"]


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
    assert "Performance" in html
    assert "Total Realized Net PnL" in html
    assert "Unrealized PnL" in html
    assert "Daily PnL" in html
    assert "Weekly PnL" in html
    assert "Monthly PnL" in html
    assert "Total Trading Fees" in html
    assert "Win Rate" in html
    assert "Profit Factor" in html
    assert "Maximum Drawdown" in html
