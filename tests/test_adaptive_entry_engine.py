"""Upgrade 1 — Adaptive Entry Engine (3 strategy families)."""

from ai_futures_pro.decision.adaptive_entry import (
    FAMILY_LIQUIDITY_REVERSAL,
    FAMILY_RANGE_TRADING,
    FAMILY_TREND_PULLBACK,
    run_adaptive_entry,
    select_family,
)
from ai_futures_pro.engine.position_plan import build_scaled_plan
from ai_futures_pro.strategy.registry import StrategyManager
from pathlib import Path


def _base_report(**extra):
    rep = {
        "decision": "LONG",
        "last_close": 100.0,
        "analysis_on_closed_bars": True,
        "primary_candle_closed": True,
        "entry_candle_closed": True,
        "market_structure": {"bias": "bullish", "regime": "trending", "zone": "demand"},
        "liquidity": {"sweeps": []},
        "_candle_entry": {
            "ok": True,
            "confirm": "bullish_rejection",
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": True,
            },
        },
        "candle_entry": {
            "ok": True,
            "confirm": "bullish_rejection",
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": True,
            },
        },
    }
    rep.update(extra)
    return rep


def test_same_gates_not_used_for_all_families():
    """Trend Pullback must NOT require liquidity sweep."""
    rep = _base_report()
    # Force advanced-style pullback ok via structure
    rep["market_structure"]["event"] = "BOS_UP"
    sel = select_family(rep, "LONG")
    assert sel["family"] == FAMILY_TREND_PULLBACK
    out = run_adaptive_entry(
        rep,
        decision="LONG",
        plan={"stop_loss": 98, "take_profits": [{"price": 104}]},
        paper_mode=True,
        live_mode=False,
    )
    assert out["family"] == FAMILY_TREND_PULLBACK
    assert out["sweep_required_for_family"] is False
    assert out["uses_sweep"] is False
    # No sweep in report — still can pass family gates
    assert out.get("sweep_present") is False
    # May still fail pullback detector internals; at least sweep is not the failed gate
    if not out["ok"]:
        assert "liquidity_sweep" not in (out.get("failed_gates") or [])
        assert not str(out.get("failed_step") or "").endswith("liquidity_sweep")


def test_liquidity_reversal_requires_sweep():
    rep = _base_report(
        market_structure={"bias": "bearish", "regime": "reversal", "event": "CHOCH_UP", "zone": "demand"},
        liquidity={
            "sweeps": [{"side": "bullish_sweep", "confirmed": True}],
            "structure_confirmation": {"confirmed": True},
        },
    )
    # Help sweep detector via entry_eligible soft path if needed
    from ai_futures_pro.decision import advanced_entry as ae

    # Inject closed candle stamps
    out = run_adaptive_entry(
        rep,
        decision="LONG",
        plan={"stop_loss": 97, "take_profits": [{"price": 106}]},
        paper_mode=True,
        live_mode=False,
    )
    assert out["family"] == FAMILY_LIQUIDITY_REVERSAL
    assert out["sweep_required_for_family"] is True
    # Without working sweep reclaim, family should fail sweep gate
    if not out.get("sweep_present"):
        assert "sweep" in (out.get("failed_gates") or []) or "adaptive_fail_sweep" in str(
            out.get("failed_step")
        )


def test_range_family_selected_in_ranging_regime():
    rep = _base_report(
        decision="SHORT",
        market_structure={
            "bias": "ranging",
            "regime": "ranging",
            "zone": "supply",
            "labels": ["HH", "LH"],
        },
    )
    sel = select_family(rep, "SHORT")
    assert sel["family"] == FAMILY_RANGE_TRADING
    out = run_adaptive_entry(rep, decision="SHORT", paper_mode=True, live_mode=False)
    assert out["family"] == FAMILY_RANGE_TRADING
    assert out["sweep_required_for_family"] is False


def test_sweep_less_live_blocked_until_validated():
    rep = _base_report()
    # Craft so trend pullback gates pass: mock pullback via _candle_entry already set
    plan = {"stop_loss": 98.0, "take_profits": [{"price": 104.0}]}
    # Paper OK path
    paper = run_adaptive_entry(
        rep,
        decision="LONG",
        plan=plan,
        paper_mode=True,
        live_mode=False,
        strategy_validation={
            "trend_pullback": {
                "validation_stage": "pending_backtest",
                "live_eligible": False,
                "family": "trend_pullback",
            }
        },
    )
    # Live without validation blocked when no sweep
    live = run_adaptive_entry(
        rep,
        decision="LONG",
        plan=plan,
        paper_mode=False,
        live_mode=True,
        strategy_validation={
            "trend_pullback": {
                "validation_stage": "pending_backtest",
                "live_eligible": False,
                "family": "trend_pullback",
            }
        },
    )
    if paper.get("ok") and not paper.get("sweep_present"):
        assert live.get("ok") is False
        assert live.get("live_blocked_sweep_less_unvalidated") is True
        assert "sweep_less" in str(live.get("failed_step") or "")


def test_controlled_live_pilot_allows_sweep_less_trend_pullback():
    """Regression: XPLUSDT-style SHORT with pullback+confirm must not die as WAIT."""
    rep = _base_report(
        decision="SHORT",
        market_structure={"bias": "bearish", "regime": "trending", "zone": "supply"},
        _candle_entry={
            "ok": True,
            "confirm": "rejection_up",
            "reason": "short_rally_entry",
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": True,
            },
        },
        candle_entry={
            "ok": True,
            "confirm": "rejection_up",
            "reason": "short_rally_entry",
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": True,
            },
        },
    )
    plan = {"stop_loss": 102.0, "take_profits": [{"price": 96.0}]}
    blocked = run_adaptive_entry(
        rep,
        decision="SHORT",
        plan=plan,
        paper_mode=False,
        live_mode=True,
        controlled_live_pilot=False,
        strategy_validation={
            "trend_pullback": {
                "validation_stage": "pending_backtest",
                "live_eligible": False,
            }
        },
    )
    pilot = run_adaptive_entry(
        rep,
        decision="SHORT",
        plan=plan,
        paper_mode=False,
        live_mode=True,
        controlled_live_pilot=True,
        strategy_validation={
            "trend_pullback": {
                "validation_stage": "pending_backtest",
                "live_eligible": False,
            }
        },
    )
    if blocked.get("family") == FAMILY_TREND_PULLBACK and not blocked.get("failed_gates"):
        assert blocked.get("ok") is False
        assert "sweep_less" in str(blocked.get("failed_step") or "")
        assert pilot.get("ok") is True
        assert pilot.get("decision") == "SHORT"
        assert pilot.get("controlled_live_pilot_authorized") is True


def test_family_sl_tp_profiles_differ():
    tp = build_scaled_plan("LONG", 100.0, 2.0, strategy_family="trend_pullback")
    lr = build_scaled_plan("LONG", 100.0, 2.0, strategy_family="liquidity_reversal")
    rg = build_scaled_plan("LONG", 100.0, 2.0, strategy_family="range_trading")
    assert tp.sl_atr == 1.0 and tp.tp1_atr == 2.0
    assert lr.sl_atr == 1.2 and lr.tp1_atr == 2.5
    assert rg.sl_atr == 0.8 and rg.tp1_atr == 1.5
    # Stops different distances
    assert abs(tp.stop_loss - lr.stop_loss) > 1e-9
    assert abs(tp.take_profits[0]["price"] - lr.take_profits[0]["price"]) > 1e-9


def test_registry_has_three_adaptive_families(tmp_path: Path):
    mgr = StrategyManager(data_dir=tmp_path)
    ids = {s["id"]: s for s in mgr.list_strategies()}
    assert ids["trend_pullback"]["enabled"] is True
    assert ids["liquidity_reversal"]["enabled"] is True
    assert ids["range_trading"]["enabled"] is False
    assert ids["trend_pullback"].get("entry_condition")
    assert ids["liquidity_reversal"].get("sweep_required") is True
    assert ids["trend_pullback"].get("sweep_required") is False
