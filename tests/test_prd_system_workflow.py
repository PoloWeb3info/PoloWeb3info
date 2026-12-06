"""PRD System Workflow — stage order + Risk→Order hard gate."""

from __future__ import annotations

from pathlib import Path

import pytest

from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import load_config
from spot_ta_bot.engines.order_engine import OrderManagementEngine
from spot_ta_bot.engines.strategy_engine import StrategyEngine
from spot_ta_bot.modules.execution import ExecutionEngine
from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal
from spot_ta_bot.workflow import WORKFLOW_STAGES, OrderIntent, RiskApproval, SystemWorkflow


EXPECTED_STAGES = [
    "binance_market_data",
    "market_scanner",
    "candle_processing",
    "technical_indicator_calculation",
    "regression_trend_analysis",
    "market_structure_detection",
    "multi_timeframe_analysis",
    "market_detection",
    "signal_generation",
    "signal_creation",
    "risk_validation",
    "position_sizing",
    "order_placement",
    "signal_confirmation",
    "fee_and_risk_calculation",
    "risk_approval",
    "paper_or_authorized_execution",
    "fill_confirmation",
    "protection_and_exit",
    "stop_take_engine",
    "trade_monitoring",
    "trade_completion",
    "pnl_calculation",
    "trading_modes",
    "api_integration",
    "database_structure",
    "backend_api",
    "security_failure",
    "admin_permissions",
    "development_phases",
    "acceptance_criteria",
    "development_instructions",
    "admin_dashboard",
]


def test_workflow_stage_catalog() -> None:
    assert list(WORKFLOW_STAGES) == EXPECTED_STAGES
    assert len(WORKFLOW_STAGES) == 33


def test_strategy_has_no_order_handles() -> None:
    strat = StrategyEngine()
    for attr in StrategyEngine.FORBIDDEN_ATTRS:
        assert not hasattr(strat, attr)
    blocked = strat.decide({"allow_trade": True, "action": "buy"})
    assert blocked["emits"] == "order_intent_only"
    assert blocked["execute"] is False
    assert blocked["reason"] in {
        "section_11_market_detection_required",
        "mandatory_conditions_not_met",
    }
    decision = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "market_detection": {"opportunity_detected": True},
            "strategy_id": "strategy_a_ema_rsi_pullback",
            "risk_validation": {"passed": True, "rejected": False, "failed": []},
            "position_sizing": {"ok": True, "quantity": 0.001, "position_size_usdt": 25.0},
            "order_placement": {"ok": True, "style": "post_only_limit", "chase_price": False},
        }
    )
    assert decision["emits"] == "order_intent_only"
    assert decision["execute"] is True
    assert "note" in decision


def test_direct_place_blocked() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    orders = OrderManagementEngine(exe)
    blocked = orders.place()
    assert blocked["executed"] is False
    assert blocked["reason"] == "direct_place_blocked_use_place_from_approval"
    assert blocked["gate"] == "hard_rule"


def test_order_requires_risk_approval() -> None:
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    orders = OrderManagementEngine(exe)
    signal = TradeSignal(
        action="buy",
        symbol="BTC/USDT",
        confidence=0.9,
        reasons=("test",),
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
    intent = OrderIntent(
        intent_id="intent-1",
        symbol="BTC/USDT",
        action="buy",
        score=90.0,
        reason="strategy_go",
    )
    denied = RiskApproval(
        approval_id="appr-1",
        intent_id="intent-1",
        allow=False,
        reason="risk_rejected_test",
        position_size_usdt=0.0,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
        fee_usdt=0.0,
    )
    result = orders.place_from_approval(
        signal=signal,
        risk=risk,
        intent=intent,
        approval=denied,
        price=50000.0,
        sl_tp_enabled=False,
    )
    assert result["executed"] is False
    assert result["gate"] == "risk_approval"
    assert "risk_rejected" in result["reason"]


def test_bot_runs_full_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "0")
    bot = SpotTABot(load_config())
    assert isinstance(bot.workflow, SystemWorkflow)
    status = bot.tick()
    assert status["prd_section"] in {"system_workflow", "admin_panel_3_1"}
    assert status["workflow"] == EXPECTED_STAGES
    assert status["order_path"] == "strategy_intent → risk_approval → order_management"
    assert status["invariant"]["strategy_never_sends_orders"] is True
    assert status["invariant"]["orders_require_risk_approval"] is True
    stages = status["workflow_stages"]
    assert set(stages) == set(EXPECTED_STAGES)
    # market-dependent stages may fail only if API down; otherwise expect ok
    if status.get("error") is None:
        assert stages["binance_market_data"]["status"] == "ok"
        assert stages["risk_approval"]["status"] == "ok"
        assert stages["paper_or_authorized_execution"]["status"] == "ok"
        assert stages["admin_dashboard"]["status"] == "ok"
        assert "gate" in (status.get("execution") or {}) or status["execution"].get("executed") is not None
