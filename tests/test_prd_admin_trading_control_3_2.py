"""PRD Admin Panel §3.2 — Trading Control Center."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import load_config
from spot_ta_bot.modules.execution.engine import ExecutionEngine, PendingOrder
from spot_ta_bot.modules.trading_control import apply_action, control_state
from spot_ta_bot.runtime_registry import register_bot


REQUIRED_ACTIONS = [
    "start_scanner",
    "stop_scanner",
    "enable_strategies",
    "disable_strategies",
    "enable_signal_generation",
    "disable_signal_generation",
    "enable_paper_trading",
    "disable_paper_trading",
    "enable_auto_execute",
    "disable_auto_execute",
    "enable_live_strategy",
    "disable_live_strategy",
    "pause_trading",
    "resume_trading",
    "cancel_pending_orders",
    "close_simulated_positions",
    "emergency_kill_switch",
]


def test_control_actions_catalog() -> None:
    for a in REQUIRED_ACTIONS:
        assert a in control_state()["actions"]


def test_kill_switch_default_does_not_liquidate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "strategy_controls.json"))
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    # open a fake position via internal path
    from spot_ta_bot.modules.risk.engine import RiskDecision
    from spot_ta_bot.modules.signals.engine import TradeSignal

    buy = TradeSignal(
        action="buy",
        symbol="BTC/USDT",
        confidence=1.0,
        reasons=("t",),
        allow_trade=True,
        confirmations=("a", "b", "c"),
        required_confirmations=3,
    )
    risk = RiskDecision(
        allow=True,
        reason="ok",
        equity_usdt=100.0,
        starting_capital_usdt=100.0,
        drawdown_pct=0.0,
        position_size_usdt=25.0,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
    )
    assert exe.execute(buy, risk, price=100.0)["executed"]
    exe.portfolio.pending_orders.append(
        PendingOrder(order_id="e1", symbol="BTC/USDT", side="buy", order_type="entry", qty=0.01, price=99.0, status="open")
    )

    class _Bot:
        execution = exe

    register_bot(_Bot())
    result = apply_action("emergency_kill_switch", policy="block_entries", reason="test")
    assert result["ok"] is True
    assert result["effects"]["new_entries_disabled"] is True
    assert result["effects"]["cancel_pending_entries"]["canceled_count"] == 1
    assert result["effects"]["position_safety"]["executed"] is False
    assert exe.portfolio.position is not None  # not liquidated
    assert result["state"]["controls"]["kill_switch_active"] is True
    # resume blocked while kill active
    blocked = apply_action("resume_trading")
    assert blocked["ok"] is False


def test_kill_switch_close_simulated_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "strategy_controls.json"))
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    from spot_ta_bot.modules.risk.engine import RiskDecision
    from spot_ta_bot.modules.signals.engine import TradeSignal

    buy = TradeSignal(
        action="buy",
        symbol="BTC/USDT",
        confidence=1.0,
        reasons=("t",),
        allow_trade=True,
        confirmations=("a", "b", "c"),
        required_confirmations=3,
    )
    risk = RiskDecision(
        allow=True,
        reason="ok",
        equity_usdt=100.0,
        starting_capital_usdt=100.0,
        drawdown_pct=0.0,
        position_size_usdt=25.0,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
    )
    exe.execute(buy, risk, price=100.0)

    class _Bot:
        execution = exe

    register_bot(_Bot())
    result = apply_action("emergency_kill_switch", policy="close_simulated")
    assert result["ok"] is True
    assert result["effects"]["position_safety"]["executed"] is True
    assert exe.portfolio.position is None


def test_live_mode_refuses_blind_close(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "strategy_controls.json"))
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")

    class _Bot:
        execution = exe

    register_bot(_Bot())
    result = apply_action("close_simulated_positions")
    assert result["ok"] is True
    assert result["effects"]["close"]["ok"] is False
    assert "live" in result["effects"]["close"]["reason"]


def test_trading_control_api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "strategy_controls.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    client = TestClient(app)
    r = client.get("/api/admin/trading-control/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["section"] == "3.2_trading_control_center"
    for a in REQUIRED_ACTIONS:
        assert a in body["actions"]
    stop = client.post(
        "/api/admin/trading-control/",
        headers={"X-Admin-Password": "change-me"},
        json={"action": "stop_scanner"},
    ).json()
    assert stop["ok"] is True
    assert stop["state"]["controls"]["scanner_enabled"] is False


def test_bot_honors_pause(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "strategy_controls.json"))
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    bot = SpotTABot(load_config())
    register_bot(bot)
    apply_action("pause_trading")
    status = bot.tick()
    assert status["strategy_controls"]["trading_paused"] is True
    assert (status.get("execution") or {}).get("gate") in {"pause", "strategy", "risk_approval", "kill_switch"} or status[
        "strategy_decision"
    ]["execute"] is False


def test_ui_mentions_controls() -> None:
    html = TestClient(app).get("/").text
    assert "Trading Control Center" in html
    assert "Emergency Kill Switch" in html
    assert "Start Scanner" in html
