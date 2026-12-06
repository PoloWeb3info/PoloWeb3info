"""PRD §11 — How the Bot Should Place a Trade (Steps 1–8)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.engines.strategy_engine import StrategyEngine
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.execution.engine import ExecutionEngine, OpenPosition, Portfolio
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import SignalEngine
from spot_ta_bot.modules.trade_placement import (
    COMPLETION_ACTIONS,
    FAILURE_ACTIONS,
    FILL_RECORD_FIELDS,
    ORDER_STYLES,
    POSITION_SIZING_INPUTS,
    PROTECTION_ACTIONS,
    RISK_VALIDATION_CHECKS,
    TIMEOUT_ACTIONS,
    TRADE_PLACEMENT_STEPS,
    OrderPlacementConfig,
    PositionSizingConfig,
    ProtectionExitConfig,
    RiskValidationConfig,
    apply_risk_validation_to_scored,
    calculate_position_size,
    confirm_fill_from_execution,
    create_buy_candidate,
    evaluate_market_detection,
    evaluate_protection_and_exit,
    evaluate_risk_validation,
    evaluate_trade_completion,
    handle_unfilled_timeout,
    plan_order_placement,
)
from spot_ta_bot.modules.trade_placement.market_detection import MARKET_DETECTION_CHECKS
from spot_ta_bot.modules.trade_placement.protection_exit import (
    average_entry_from_fills,
    recalculate_exits,
)
from spot_ta_bot.workflow import WORKFLOW_STAGES


def test_workflow_includes_market_detection_stage() -> None:
    assert "market_detection" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("market_detection") > WORKFLOW_STAGES.index("multi_timeframe_analysis")
    assert WORKFLOW_STAGES.index("market_detection") < WORKFLOW_STAGES.index("signal_generation")
    assert "signal_creation" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("signal_creation") > WORKFLOW_STAGES.index("signal_generation")
    assert "risk_validation" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("risk_validation") > WORKFLOW_STAGES.index("signal_creation")
    assert "position_sizing" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("position_sizing") > WORKFLOW_STAGES.index("risk_validation")
    assert "order_placement" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("order_placement") > WORKFLOW_STAGES.index("position_sizing")
    assert WORKFLOW_STAGES.index("order_placement") < WORKFLOW_STAGES.index("signal_confirmation")
    assert "fill_confirmation" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("fill_confirmation") > WORKFLOW_STAGES.index("paper_or_authorized_execution")
    assert WORKFLOW_STAGES.index("fill_confirmation") < WORKFLOW_STAGES.index("trade_monitoring")
    assert "protection_and_exit" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("protection_and_exit") > WORKFLOW_STAGES.index("fill_confirmation")
    assert WORKFLOW_STAGES.index("protection_and_exit") < WORKFLOW_STAGES.index("trade_monitoring")
    assert "trade_completion" in WORKFLOW_STAGES
    assert WORKFLOW_STAGES.index("trade_completion") > WORKFLOW_STAGES.index("trade_monitoring")
    assert WORKFLOW_STAGES.index("trade_completion") < WORKFLOW_STAGES.index("pnl_calculation")


def test_trade_placement_steps_scaffold() -> None:
    assert TRADE_PLACEMENT_STEPS[0]["id"] == "market_detection"
    assert TRADE_PLACEMENT_STEPS[0]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[1]["id"] == "signal_creation"
    assert TRADE_PLACEMENT_STEPS[1]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[2]["id"] == "risk_validation"
    assert TRADE_PLACEMENT_STEPS[2]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[2]["step"] == "3"
    assert TRADE_PLACEMENT_STEPS[3]["id"] == "position_sizing"
    assert TRADE_PLACEMENT_STEPS[3]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[3]["step"] == "4"
    assert TRADE_PLACEMENT_STEPS[4]["id"] == "order_placement"
    assert TRADE_PLACEMENT_STEPS[4]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[4]["step"] == "5"
    assert TRADE_PLACEMENT_STEPS[5]["id"] == "fill_confirmation"
    assert TRADE_PLACEMENT_STEPS[5]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[5]["step"] == "6"
    assert TRADE_PLACEMENT_STEPS[6]["id"] == "protection_and_exit"
    assert TRADE_PLACEMENT_STEPS[6]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[6]["step"] == "7"
    assert TRADE_PLACEMENT_STEPS[7]["id"] == "trade_completion"
    assert TRADE_PLACEMENT_STEPS[7]["status"] == "implemented"
    assert TRADE_PLACEMENT_STEPS[7]["step"] == "8"
    assert len(MARKET_DETECTION_CHECKS) == 6
    assert len(RISK_VALIDATION_CHECKS) == 10
    assert len(POSITION_SIZING_INPUTS) == 6
    assert len(FILL_RECORD_FIELDS) == 6
    assert len(PROTECTION_ACTIONS) == 5
    assert len(FAILURE_ACTIONS) == 4
    assert len(COMPLETION_ACTIONS) == 7
    assert "post_only_limit" in ORDER_STYLES
    assert "never_blindly_resubmit" in TIMEOUT_ACTIONS


def _full_opportunity_analysis() -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": 100.0,
                "rsi": 42.0,
                "rsi_rising": True,
                "macd_hist": 0.1,
                "ema_pullback_near_20": True,
                "volume_ratio": 1.5,
                "volume_breakout": True,
            },
            "config": {"rsi_buy_below": 30},
        },
        regression={
            "ready": True,
            "classification": "bullish",
            "near_lower": True,
            "channel_signals": {"buy_candidates": ["lower_channel_reclaim"]},
        },
    )


def _mtf() -> dict:
    return {
        "ready": True,
        "direction": {"bias": "bullish"},
        "confirmation": {"bias": "bullish"},
        "entry": {"bias": "bullish", "pullback": True},
        "confluence": {
            "buy_candidate": True,
            "veto": False,
            "checks": [
                {"code": "h1_bullish", "ok": True},
                {"code": "m15_bullish", "ok": True},
                {"code": "m5_pullback", "ok": True},
                {"code": "rsi_bullish_recovery", "ok": True},
                {"code": "regression_lower_reclaim", "ok": True},
                {"code": "volume_confirmation", "ok": True},
            ],
        },
    }


def test_market_detection_full_checklist() -> None:
    det = evaluate_market_detection(
        symbol="BTC/USDT",
        analysis=_full_opportunity_analysis(),
        market=MarketSnapshot(symbol="BTC/USDT", ready=True, volume={"ratio": 1.5}),
        mtf=_mtf(),
    )
    assert det.places_order is False
    assert det.opportunity_detected is True
    assert det.failed == []
    assert len(det.checks) == 6
    d = det.as_dict()
    assert d["hard_rule"] == "no_immediate_buy_on_single_indicator"
    assert d["places_order"] is False


def test_rsi_oversold_alone_is_not_opportunity() -> None:
    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {"rsi": 28.0, "close": 100.0},
            "config": {"rsi_buy_below": 30},
        },
        regression={"ready": True},
    )
    det = evaluate_market_detection(
        symbol="BTC/USDT",
        analysis=analysis,
        market=MarketSnapshot(symbol="BTC/USDT", ready=True),
        mtf={"ready": True, "direction": {"bias": "bearish"}, "confirmation": {"bias": "neutral"}},
    )
    assert det.opportunity_detected is False
    assert "rsi_recovery" in det.failed
    assert "positive_1h_trend" in det.failed


def test_rsi_oversold_not_a_buy_vote() -> None:
    eng = SignalEngine()
    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {"rsi": 25.0, "close": 100.0, "ema_9": 99.0, "ema_20": 100.0},
            "config": {"rsi_buy_below": 30, "rsi_sell_above": 70},
        },
        regression={"ready": True, "classification": "sideways"},
    )
    market = MarketSnapshot(symbol="BTC/USDT", ready=True, order_book={"spread_bps": 2, "depth_quote": 10_000})
    contribs = eng.collect_core_contributions(analysis=analysis, market=market)
    rsi_buys = [c for c in contribs if c.factor == "rsi" and c.side == "buy"]
    rsi_oversold_buy = [c for c in contribs if c.code == "rsi_oversold"]
    assert rsi_oversold_buy == []
    context = [c for c in contribs if c.code == "rsi_oversold_context_only"]
    assert context and context[0].side == "neutral"
    assert rsi_buys == [] or all(c.code != "rsi_oversold" for c in rsi_buys)


def test_strategy_blocks_buy_without_section_11() -> None:
    strat = StrategyEngine()
    blocked = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "market_detection": {"opportunity_detected": False},
        }
    )
    assert blocked["execute"] is False
    assert blocked["reason"] == "section_11_market_detection_required"


def test_risk_validation_passes_healthy_portfolio() -> None:
    portfolio = Portfolio(quote_usdt=100.0, starting_capital_usdt=100.0)
    result = evaluate_risk_validation(
        portfolio=portfolio,
        cfg=RiskValidationConfig(),
        buy_candidate={"direction": "BUY", "symbol": "BTCUSDT"},
        scored={"action": "buy", "executable_buy_candidate": True},
    )
    assert result.passed is True
    assert result.rejected is False
    assert result.failed == []
    assert len(result.checks) == 10
    d = result.as_dict()
    assert d["hard_rule"] == "reject_if_any_risk_condition_fails"
    assert d["places_order"] is False
    assert d["economics"]["expected_net_usdt"] > 0


def test_risk_validation_rejects_insufficient_equity() -> None:
    portfolio = Portfolio(quote_usdt=1.0, starting_capital_usdt=1.0)
    result = evaluate_risk_validation(
        portfolio=portfolio,
        cfg=RiskValidationConfig(min_equity_usdt=10.0),
        buy_candidate={"direction": "BUY"},
        scored={"action": "buy", "executable_buy_candidate": True},
    )
    assert result.rejected is True
    assert "current_equity" in result.failed
    assert "available_usdt" in result.failed or "maximum_position_size" in result.failed


def test_risk_validation_rejects_existing_position() -> None:
    portfolio = Portfolio(quote_usdt=50.0, starting_capital_usdt=100.0)
    portfolio.position = OpenPosition(
        symbol="BTC/USDT",
        qty=0.001,
        entry_px=100.0,
        stop_px=99.0,
        take_px=101.5,
        opened_at=0.0,
        size_usdt=10.0,
    )
    result = evaluate_risk_validation(
        portfolio=portfolio,
        cfg=RiskValidationConfig(allow_existing_position=False),
        buy_candidate={"direction": "BUY", "symbol": "BTC/USDT"},
        scored={"action": "buy", "symbol": "BTC/USDT"},
    )
    assert result.rejected is True
    assert "existing_positions" in result.failed


def test_risk_validation_accepts_trade_signal_object_in_scored() -> None:
    """scored['signal'] may be a TradeSignal dataclass — must not call .get on it."""
    from spot_ta_bot.modules.signals.engine import TradeSignal

    portfolio = Portfolio(quote_usdt=100.0, starting_capital_usdt=100.0)
    signal = TradeSignal(
        action="buy",
        symbol="ETH/USDT",
        confidence=0.8,
        reasons=("test",),
        allow_trade=True,
    )
    result = evaluate_risk_validation(
        portfolio=portfolio,
        cfg=RiskValidationConfig(allow_existing_position=True, min_equity_usdt=10.0),
        buy_candidate={"direction": "BUY"},
        scored={"action": "buy", "signal": signal},
    )
    assert "existing_positions" not in (result.failed or [])
    # No AttributeError; symbol resolved from TradeSignal.
    assert any(c.id == "existing_positions" and c.passed for c in result.checks)


def test_risk_validation_rejects_daily_loss_breach() -> None:
    import time

    portfolio = Portfolio(quote_usdt=100.0, starting_capital_usdt=100.0)
    portfolio.fills = [{"ts": time.time(), "pnl": -10.0}]  # 10% of starting on max 5%
    result = evaluate_risk_validation(
        portfolio=portfolio,
        cfg=RiskValidationConfig(max_daily_loss_pct=5.0),
        buy_candidate={"direction": "BUY"},
        scored={"action": "buy"},
    )
    assert result.rejected is True
    assert "maximum_daily_loss" in result.failed


def test_apply_risk_validation_demotes_buy() -> None:
    scored = {
        "action": "buy",
        "allow_trade": True,
        "executable_buy_candidate": True,
        "reasons": [],
    }
    validation = {
        "passed": False,
        "rejected": True,
        "failed": ["available_usdt", "minimum_expected_net_reward"],
    }
    out = apply_risk_validation_to_scored(scored, validation)
    assert out["action"] == "hold"
    assert out["allow_trade"] is False
    assert out["executable_buy_candidate"] is False
    assert "section_11_risk_validation_failed" in out["reasons"]


def test_strategy_blocks_buy_without_risk_validation() -> None:
    strat = StrategyEngine()
    blocked = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "market_detection": {"opportunity_detected": True},
            "strategy_id": "strategy_b_regression_channel_reclaim",
            "risk_validation": {"passed": False, "rejected": True, "failed": ["current_equity"]},
        }
    )
    assert blocked["execute"] is False
    assert blocked["reason"] == "section_11_risk_validation_failed"


def test_position_sizing_uses_full_economics_not_sl_pct_alone() -> None:
    result = calculate_position_size(
        equity_usdt=100.0,
        available_usdt=100.0,
        entry_price=100.0,
        stop_loss_price=99.0,
        estimated_exit_price=101.5,
        cfg=PositionSizingConfig(
            risk_per_trade_pct=1.0,
            max_position_frac=0.25,
            taker_fee_rate=0.001,
            slippage_bps_one_way=5.0,
        ),
    )
    assert result.ok is True
    assert result.uses_stop_loss_pct_alone is False
    assert result.quantity > 0
    assert result.entry_commission_usdt > 0
    assert result.exit_commission_at_stop_usdt > 0
    assert result.slippage_allowance_usdt > 0
    assert result.estimated_exit_price == 101.5
    assert result.stop_loss_price == 99.0
    d = result.as_dict()
    assert d["hard_rule"] == "not_stop_loss_pct_alone"
    assert d["places_order"] is False
    assert set(i["id"] for i in d["required_inputs"]) == set(POSITION_SIZING_INPUTS)
    # Full economic size must be smaller than naive SL%-only (fees+slip inflate risk/unit)
    assert result.position_size_usdt < result.naive_sl_pct_only_size_usdt
    assert result.max_loss_if_stopped_usdt <= result.risk_budget_usdt + 1e-6


def test_position_sizing_rejects_invalid_exit() -> None:
    result = calculate_position_size(
        equity_usdt=100.0,
        available_usdt=100.0,
        entry_price=100.0,
        stop_loss_price=99.0,
        estimated_exit_price=99.5,  # not above entry
        cfg=PositionSizingConfig(),
    )
    assert result.ok is False
    assert "invalid_estimated_exit_price" in result.reasons


def test_strategy_blocks_buy_without_position_sizing() -> None:
    strat = StrategyEngine()
    blocked = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "market_detection": {"opportunity_detected": True},
            "strategy_id": "strategy_b_regression_channel_reclaim",
            "risk_validation": {"passed": True, "rejected": False, "failed": []},
            "position_sizing": {"ok": False, "reasons": ["position_below_minimum"]},
        }
    )
    assert blocked["execute"] is False
    assert blocked["reason"] == "section_11_position_sizing_failed"


def test_order_placement_prefers_post_only_limit(monkeypatch) -> None:
    monkeypatch.setenv("INSTANT_SIGNAL_ENTRY", "0")
    plan = plan_order_placement(
        entry_price=100.0,
        quantity=0.25,
        position_size_usdt=25.0,
        order_book={"best_bid": 99.98, "best_ask": 100.02, "spread_bps": 4.0, "depth_quote": 5000},
        cfg=OrderPlacementConfig(prefer_post_only=True),
        allow_trade=True,
    )
    assert plan.ok is True
    assert plan.style in {"post_only_limit", "limit"}
    assert plan.chase_price is False
    assert plan.post_only is True or plan.style == "limit"
    assert plan.limit_price is not None and plan.limit_price <= 99.98
    d = plan.as_dict()
    assert d["hard_rule"] == "do_not_chase_price;never_blindly_resubmit"
    assert d["places_order"] is False
    assert "cancel_order" in d["timeout_policy"]


def test_order_placement_does_not_chase_when_slippage_exceeded() -> None:
    plan = plan_order_placement(
        entry_price=100.0,
        quantity=0.25,
        position_size_usdt=25.0,
        order_book={"best_bid": 99.0, "best_ask": 101.0, "spread_bps": 200.0, "depth_quote": 10},
        cfg=OrderPlacementConfig(
            max_spread_bps_for_limit=15.0,
            strategy_slippage_limit_bps=10.0,
            allow_marketable_within_slippage=True,
            allow_market_within_slippage=False,
        ),
        allow_trade=True,
    )
    assert plan.ok is False
    assert plan.style == "hold_no_chase"
    assert "do_not_chase_price" in plan.reasons


def test_unfilled_timeout_never_blindly_resubmits() -> None:
    order = {
        "order_id": "entry_demo",
        "status": "open",
        "created_at": 0.0,
        "qty": 1.0,
        "meta": {"filled_qty": 0.2},
    }
    result = handle_unfilled_timeout(order=order, now=120.0, timeout_sec=60.0, re_evaluate=True)
    assert result.timed_out is True
    assert result.canceled is True
    assert result.cancellation_verified is True
    assert result.partial_fills_reconciled is True
    assert result.signal_reevaluated is True
    assert result.blindly_resubmitted is False
    assert order["status"] == "canceled"
    assert result.filled_qty == 0.2
    assert "never_blindly_resubmit" in result.actions


def test_fill_confirmation_records_execution_event() -> None:
    conf = confirm_fill_from_execution(
        exec_result={
            "executed": True,
            "fill": {
                "qty": 0.001,
                "price": 44000.0,
                "fee": 0.044,
                "commission_asset": "USDT",
                "ts": 1_700_000_000.0,
                "side": "buy",
                "symbol": "BTC/USDT",
                "order_id": "ord_1",
            },
            "order_id": "ord_1",
        }
    )
    assert conf.confirmed is True
    assert conf.trade_completed is True
    assert conf.submitted_only is False
    assert conf.actual_filled_quantity == 0.001
    assert conf.average_fill_price == 44000.0
    assert conf.commission == 0.044
    assert conf.commission_asset == "USDT"
    assert conf.execution_time == 1_700_000_000.0
    assert conf.order_status == "FILLED"
    d = conf.as_dict()
    assert d["hard_rule"] == "submitted_order_is_not_completed_trade"
    assert [f["id"] for f in d["recorded_fields"]] == list(FILL_RECORD_FIELDS)


def test_submitted_order_is_not_completed_trade() -> None:
    conf = confirm_fill_from_execution(
        exec_result={
            "ok": True,
            "pending": True,
            "executed": False,
            "order_id": "entry_resting",
            "gate": "order_placement_pending",
        }
    )
    assert conf.confirmed is False
    assert conf.trade_completed is False
    assert conf.submitted_only is True
    assert conf.order_status == "NEW"
    assert "submitted_order_is_not_completed_trade" in conf.notes


def test_average_entry_and_recalc_exits_from_fills() -> None:
    avg, qty = average_entry_from_fills(
        [
            {"side": "buy", "qty": 1.0, "price": 100.0},
            {"side": "buy", "qty": 1.0, "price": 102.0},
            {"side": "sell", "qty": 0.5, "price": 103.0},
        ]
    )
    assert qty == 2.0
    assert abs(avg - 101.0) < 1e-9
    stop, take = recalculate_exits(average_entry=101.0, stop_loss_pct=1.0, take_profit_pct=1.5)
    assert abs(stop - 99.99) < 1e-6
    assert abs(take - 102.515) < 1e-6


def test_protection_and_exit_places_and_verifies(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "strategy_controls.json"))
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.position = OpenPosition(
        symbol="BTC/USDT",
        qty=0.01,
        entry_px=100.0,
        stop_px=0.0,
        take_px=0.0,
        opened_at=0.0,
        size_usdt=10.0,
    )
    exe.portfolio.fills = [{"side": "buy", "qty": 0.01, "price": 100.5, "symbol": "BTC/USDT"}]
    result = evaluate_protection_and_exit(
        execution=exe,
        fill_confirmation={
            "confirmed": True,
            "trade_completed": True,
            "average_fill_price": 100.5,
        },
        position_sizing={
            "prices": {
                "entry_price": 100.0,
                "stop_loss_price": 99.0,
                "estimated_exit_price": 101.5,
                "stop_loss_pct": 1.0,
            }
        },
        cfg=ProtectionExitConfig(stop_loss_pct=1.0, take_profit_pct=1.5),
        mark_price=100.6,
    )
    assert result.ok is True
    assert result.failure is False
    assert result.protection_active is True
    assert result.verified is True
    assert abs(result.actual_average_entry - 100.5) < 1e-9
    assert abs(result.stop_loss_price - 99.495) < 1e-6
    assert abs(result.take_profit_price - 102.0075) < 1e-6
    assert len(result.protective_orders) == 2
    assert "calculate_actual_average_entry" in result.actions_taken
    assert "monitor_position_continuously" in result.actions_taken
    assert result.as_dict()["hard_rule"] == "protection_required_after_fill;fail_stops_new_entries"
    verify = exe.verify_protection_active()
    assert verify["active"] is True


def test_protection_failure_stops_entries_and_alerts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "strategy_controls.json"))
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.position = OpenPosition(
        symbol="BTC/USDT",
        qty=0.01,
        entry_px=100.0,
        stop_px=0.0,
        take_px=0.0,
        opened_at=0.0,
        size_usdt=10.0,
    )

    def _boom(**_kwargs):
        return {"ok": False, "reason": "sim_place_failed", "orders": []}

    monkeypatch.setattr(exe, "place_protective_exits", _boom)
    result = evaluate_protection_and_exit(
        execution=exe,
        fill_confirmation={"confirmed": True, "trade_completed": True, "average_fill_price": 100.0},
        cfg=ProtectionExitConfig(emergency_policy="protect_with_stops"),
        mark_price=100.0,
    )
    assert result.ok is False
    assert result.failure is True
    assert result.protection_active is False
    assert result.critical_alert is not None
    assert result.critical_alert["level"] == "critical"
    assert result.critical_alert["code"] == "protection_placement_failed"
    assert "stop_opening_new_positions" in result.actions_taken
    assert "trigger_critical_alert" in result.actions_taken
    assert "reconcile_exchange_order_state" in result.actions_taken
    assert "apply_emergency_exit_procedure" in result.actions_taken
    assert result.emergency is not None
    assert result.emergency["stopped_new_positions"] is True
    from spot_ta_bot.modules.strategy_controls import load_controls

    ctrl = load_controls()
    assert ctrl.kill_switch_active is True
    assert "protection_failure" in ctrl.kill_switch_reason


def test_trade_completion_records_net_pnl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    exe = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    exe.portfolio.fills = [
        {
            "side": "buy",
            "symbol": "BTC/USDT",
            "qty": 1.0,
            "price": 100.0,
            "fee": 0.1,
            "commission": 0.1,
            "ts": 1_000.0,
        },
        {
            "side": "sell",
            "symbol": "BTC/USDT",
            "qty": 1.0,
            "price": 103.0,
            "fee": 0.103,
            "commission": 0.103,
            "pnl": 2.697,
            "reason": "take_profit",
            "ts": 1_100.0,
        },
    ]
    exe.portfolio.realized_pnl_usdt = 2.697
    exe.portfolio.fees_usdt = 0.203
    exe.portfolio.position = None
    result = evaluate_trade_completion(
        execution=exe,
        position_sizing={
            "prices": {"entry_price": 100.0, "estimated_exit_price": 103.0, "stop_loss_price": 99.0},
            "slippage_allowance_usdt": 0.0,
        },
        scored={"strategy_id": "strategy_b_regression_channel_reclaim", "score": 86, "signal_id": "sig_1"},
        buy_candidate={"symbol": "BTCUSDT", "direction": "BUY", "strategy": "Regression Pullback"},
        fill_confirmation={"confirmed": True, "average_fill_price": 100.0, "actual_filled_quantity": 1.0},
    )
    assert result.completed is True
    assert result.idle is False
    assert abs(result.gross_pnl_usdt - 3.0) < 1e-9
    assert abs(result.commissions_usdt - 0.203) < 1e-9
    assert result.execution_costs_usdt >= 0.0
    assert abs(result.realized_net_pnl_usdt - (3.0 - 0.203 - result.execution_costs_usdt)) < 1e-9
    assert result.strategy_snapshot is not None
    assert result.strategy_snapshot["strategy_id"] == "strategy_b_regression_channel_reclaim"
    assert result.performance is not None
    assert "record_actual_exit_fills" in result.actions_taken
    assert "store_complete_strategy_snapshot" in result.actions_taken
    assert result.as_dict()["hard_rule"] == "close_records_realized_net_not_gross_alone"


def test_trade_completion_idle_without_close() -> None:
    result = evaluate_trade_completion(execution=None)
    assert result.completed is False
    assert result.idle is True
    assert "no_closed_position" in result.reasons


def test_strategy_blocks_buy_without_order_placement() -> None:
    strat = StrategyEngine()
    blocked = strat.decide(
        {
            "allow_trade": True,
            "action": "buy",
            "classification": "qualified_candidate",
            "score_authorizes_trade": False,
            "executable_buy_candidate": True,
            "market_detection": {"opportunity_detected": True},
            "strategy_id": "strategy_b_regression_channel_reclaim",
            "risk_validation": {"passed": True, "rejected": False, "failed": []},
            "position_sizing": {"ok": True, "quantity": 0.01, "position_size_usdt": 25.0},
            "order_placement": {"ok": False, "style": "hold_no_chase", "reasons": ["do_not_chase_price"]},
        }
    )
    assert blocked["execute"] is False
    assert blocked["reason"] == "section_11_order_placement_blocked"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_buy_candidate_shape_is_prd_example() -> None:
    scored = {
        "action": "buy",
        "score": 86,
        "classification": "qualified_candidate",
        "classification_label": "Qualified Candidate",
        "signal_id": "sig_demo",
        "strategy_id": "strategy_b_regression_channel_reclaim",
        "allow_trade": True,
        "executable_buy_candidate": False,  # still a candidate; not an order
        "strategy_timeframe": "5m",
        "market_detection": {"opportunity_detected": True, "opportunity_id": "opp_1"},
    }
    cand = create_buy_candidate(symbol="BTC/USDT", scored=scored)
    assert cand is not None
    d = cand.as_dict()
    assert d["places_order"] is False
    assert d["symbol"] == "BTCUSDT"
    assert d["direction"] == "BUY"
    assert d["strategy"] == "Regression Pullback"
    assert d["score_display"] == "86/100"
    assert d["timeframe"] == "5m"
    assert d["signal_status"] == "Qualified"
    assert d["meta"]["example_shape"]["Signal Status"] == "Qualified"
    assert "illustrative" in d["illustrative_note"].lower()


def test_admin_trade_placement(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/trade-placement/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "11_how_the_bot_should_place_a_trade"
    assert body["hard_rule"] == "no_immediate_buy_on_single_indicator"
    assert len(body["step_1_checks"]) == 6
    assert len(body["step_3_checks"]) == 10
    assert len(body["step_4_inputs"]) == 6
    assert body["steps"][0]["id"] == "market_detection"
    assert body["steps"][1]["id"] == "signal_creation"
    assert body["steps"][2]["id"] == "risk_validation"
    assert body["steps"][3]["id"] == "position_sizing"
    assert body["steps"][4]["id"] == "order_placement"
    assert body["steps"][5]["id"] == "fill_confirmation"
    assert body["steps"][6]["id"] == "protection_and_exit"
    assert body["steps"][7]["id"] == "trade_completion"
    assert "risk_validation_step_3" in body["features"]
    assert "position_sizing_step_4" in body["features"]
    assert "order_placement_step_5" in body["features"]
    assert "fill_confirmation_step_6" in body["features"]
    assert "protection_and_exit_step_7" in body["features"]
    assert "trade_completion_step_8" in body["features"]
    assert "submitted_order_is_not_completed_trade" in body["features"]
    assert "protection_required_after_fill" in body["features"]
    assert "close_records_realized_net_not_gross_alone" in body["features"]
    assert "do_not_chase_price" in body["features"]
    assert "never_blindly_resubmit" in body["features"]
    assert "not_stop_loss_pct_alone" in body["features"]
    assert body["step_2_example_shape"]["Signal Score"] == "86/100"
    assert "post_only_limit" in body["step_5_styles"]
    assert "cancel_order" in body["step_5_timeout_policy"]
    assert len(body["step_6_fields"]) == 6
    assert body["step_6_fields"][0]["id"] == "actual_filled_quantity"
    assert len(body["step_7_actions"]) == 5
    assert body["step_7_actions"][0] == "calculate_actual_average_entry"
    assert "stop_opening_new_positions" in body["step_7_failure_actions"]
    assert len(body["step_8_actions"]) == 7
    assert body["step_8_actions"][0]["id"] == "record_actual_exit_fills"
    assert body["step_8_actions"][-1]["id"] == "store_complete_strategy_snapshot"

    r2 = client.get("/api/admin/trade-placement/market-detection", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    assert r2.json()["places_order"] is False
    assert r2.json()["step"] == "1_market_detection"

    r3 = client.get("/api/admin/trade-placement/signal-creation", headers={"X-Admin-Password": "change-me"})
    assert r3.status_code == 200
    assert r3.json()["step"] == "2_signal_creation"
    assert r3.json()["places_order"] is False

    r4 = client.get("/api/admin/trade-placement/risk-validation", headers={"X-Admin-Password": "change-me"})
    assert r4.status_code == 200
    body4 = r4.json()
    assert body4["step"] == "3_risk_validation"
    assert body4["places_order"] is False
    assert body4["hard_rule"] == "reject_if_any_risk_condition_fails"
    assert "validation" in body4

    r5 = client.get("/api/admin/trade-placement/position-sizing", headers={"X-Admin-Password": "change-me"})
    assert r5.status_code == 200
    body5 = r5.json()
    assert body5["step"] == "4_position_sizing"
    assert body5["places_order"] is False
    assert body5["hard_rule"] == "not_stop_loss_pct_alone"
    assert "sizing" in body5
    assert body5["sizing"]["comparison"]["uses_stop_loss_pct_alone"] is False

    r6 = client.get("/api/admin/trade-placement/order-placement", headers={"X-Admin-Password": "change-me"})
    assert r6.status_code == 200
    body6 = r6.json()
    assert body6["step"] == "5_order_placement"
    assert body6["places_order"] is False
    assert body6["hard_rule"] == "do_not_chase_price;never_blindly_resubmit"
    assert "plan" in body6
    assert body6["plan"]["chase_price"] is False
    assert "never_blindly_resubmit" in body6["timeout_policy"]

    r7 = client.get("/api/admin/trade-placement/fill-confirmation", headers={"X-Admin-Password": "change-me"})
    assert r7.status_code == 200
    body7 = r7.json()
    assert body7["step"] == "6_fill_confirmation"
    assert body7["places_order"] is False
    assert body7["hard_rule"] == "submitted_order_is_not_completed_trade"
    assert "confirmation" in body7
    assert len(body7["recorded_fields"]) == 6

    r8 = client.get("/api/admin/trade-placement/protection-and-exit", headers={"X-Admin-Password": "change-me"})
    assert r8.status_code == 200
    body8 = r8.json()
    assert body8["step"] == "7_protection_and_exit"
    assert body8["places_order"] is False
    assert body8["hard_rule"] == "protection_required_after_fill;fail_stops_new_entries"
    assert "protection" in body8
    assert "calculate_actual_average_entry" in body8["required_actions"]
    assert "apply_emergency_exit_procedure" in body8["failure_actions"]

    r9 = client.get("/api/admin/trade-placement/trade-completion", headers={"X-Admin-Password": "change-me"})
    assert r9.status_code == 200
    body9 = r9.json()
    assert body9["step"] == "8_trade_completion"
    assert body9["places_order"] is False
    assert body9["hard_rule"] == "close_records_realized_net_not_gross_alone"
    assert "completion" in body9
    assert "record_actual_exit_fills" in body9["required_actions"]
    assert body9["completion"]["idle"] is True or body9["completion"]["completed"] in {True, False}
