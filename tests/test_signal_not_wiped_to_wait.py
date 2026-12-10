"""Regression: Gate PASS + pullback must keep SHORT signal (not false decision_wait)."""

from ai_futures_pro.decision.adaptive_entry import run_adaptive_entry
from ai_futures_pro.decision.entry_decision_engine import run_entry_decision_engine
from ai_futures_pro.decision.gate_intelligence import build_gate_intelligence
from ai_futures_pro.strategy.validation import default_validation


def test_xpl_style_pilot_path_final_decision_not_decision_wait():
    """XPLUSDT bug: all gates PASS but Final Decision said decision_wait.

    Root cause was Adaptive running without controlled_live_pilot during analyze,
    failing sweep-less live, wiping SHORT→WAIT, then EDE reporting decision_wait.
    """
    candle = {
        "ok": True,
        "confirm": "rejection_up",
        "reason": "short_rally_entry",
        "gates": {
            "pullback_zone": True,
            "pressure_fade": True,
            "candle_confirm": True,
        },
    }
    rep = {
        "symbol": "XPLUSDT",
        "decision": "SHORT",
        "setup_score": 74.0,
        "last_close": 1.0,
        "market_structure": {"bias": "bearish", "regime": "trending", "zone": "supply"},
        "analysis_on_closed_bars": True,
        "primary_candle_closed": True,
        "entry_candle_closed": True,
        "_candle_entry": candle,
        "candle_entry": candle,
        "advanced_entry": {
            "ok": True,
            "gates": {
                "pullback": True,
                "candle_closes": True,
                "liquidity_sweep": False,
                "regime": True,
                "entry_quality": True,
            },
            "steps": {"1_market_regime": {"regime": "trending"}},
        },
    }
    validation = {
        "trend_pullback": {
            **default_validation("trend_pullback"),
            "id": "trend_pullback",
            "validation_stage": "pending_backtest",
            "live_eligible": False,
        }
    }
    plan = {"stop_loss": 1.02, "take_profits": [{"price": 0.96}]}

    without_pilot = run_adaptive_entry(
        rep,
        decision="SHORT",
        plan=plan,
        live_mode=True,
        paper_mode=False,
        controlled_live_pilot=False,
        strategy_validation=validation,
    )
    with_pilot = run_adaptive_entry(
        rep,
        decision="SHORT",
        plan=plan,
        live_mode=True,
        paper_mode=False,
        controlled_live_pilot=True,
        strategy_validation=validation,
    )
    assert without_pilot.get("ok") is False
    assert "sweep_less" in str(without_pilot.get("failed_step") or "")
    assert with_pilot.get("ok") is True, with_pilot
    assert with_pilot.get("decision") == "SHORT"

    ede = run_entry_decision_engine(
        {**rep, "adaptive_entry": with_pilot},
        decision="SHORT",
        candle=candle,
        advanced=rep["advanced_entry"],
        strategy_validation=validation,
        paper_mode=False,
        live_mode=True,
        controlled_live_pilot=True,
    )
    assert ede["ok"] is True, ede
    assert ede["primary"] != "decision_wait"
    assert ede["setup_family"] == "pullback_continuation"

    td = {
        "symbol": "XPLUSDT",
        "decision": "SHORT",
        "signal_side": "SHORT",
        "setup_score": 74.0,
        "should_trade": True,
        "candle_entry": candle,
        "adaptive_entry": with_pilot,
        "advanced_entry": rep["advanced_entry"],
        "entry_decision_engine": ede,
        "late_entry": {"ok": True, "late": False, "eligible": True},
        "dynamic_rr": {"ok": True, "gross_rr": 2.0, "net_rr": 1.82},
    }
    gi = build_gate_intelligence(td, report=rep, ede=ede)
    final = next(g for g in gi["gates"] if g["id"] == "final_decision")
    assert final["status"] == "PASS", final
    assert "decision_wait" not in str(final.get("message") or "")
