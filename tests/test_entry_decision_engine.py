"""Entry Decision Engine — developer-required entry authority."""

from pathlib import Path

from ai_futures_pro.decision.entry_decision_engine import (
    classify_setup_family,
    run_entry_decision_engine,
)
from ai_futures_pro.strategy.registry import StrategyManager
from ai_futures_pro.strategy.validation import (
    BASELINE_OLD_LOGIC,
    compare_to_baseline,
    default_validation,
)


def test_trend_chase_always_blocked():
    report = {
        "decision": "LONG",
        "entry_reason": "momentum_chase_hh_supply",
        "advanced_entry": {
            "gates": {"pullback": False, "candle_closes": True, "liquidity_sweep": False},
            "steps": {"1_market_regime": {"regime": "trending"}},
        },
        "candle_entry": {
            "ok": False,
            "gates": {"pullback_zone": False, "pressure_fade": False, "candle_confirm": True},
            "reason": "no_pullback",
        },
    }
    clf = classify_setup_family(report, "LONG")
    assert clf["family"] == "trend_chase"
    ede = run_entry_decision_engine(report, decision="LONG", paper_mode=True, live_mode=False)
    assert ede["ok"] is False
    assert ede["primary"] == "trend_following_entry_disabled"
    assert "no_trend_following_market_entry" in ede["rules"]


def test_pullback_confirmation_required_for_continuation():
    report = {
        "decision": "LONG",
        "advanced_entry": {
            "gates": {
                "pullback": True,
                "candle_closes": True,
                "liquidity_sweep": True,
                "regime": True,
                "entry_quality": True,
            },
            "steps": {"1_market_regime": {"regime": "trending"}},
            "ok": True,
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
    ede = run_entry_decision_engine(
        report,
        decision="LONG",
        paper_mode=True,
        live_mode=False,
        strategy_validation={
            "trend_pullback": {
                **default_validation("trend_pullback"),
                "id": "trend_pullback",
            }
        },
    )
    assert ede["setup_family"] == "pullback_continuation"
    assert ede["ok"] is True
    assert ede["authorizing_strategy"] == "trend_pullback"


def test_ranging_requires_validated_strategy():
    report = {
        "decision": "SHORT",
        "advanced_entry": {
            "gates": {"pullback": True, "candle_closes": True, "liquidity_sweep": True},
            "steps": {"1_market_regime": {"regime": "ranging"}},
        },
        "candle_entry": {
            "ok": True,
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": True,
            },
        },
    }
    ede = run_entry_decision_engine(
        report,
        decision="SHORT",
        paper_mode=True,
        live_mode=False,
        strategy_validation={
            "mean_reversion": {
                **default_validation("mean_reversion"),
                "id": "mean_reversion",
                "validation_stage": "pending_backtest",
            }
        },
    )
    assert ede["setup_family"] == "ranging"
    assert ede["ok"] is False
    assert ede["primary"] == "ranging_strategy_not_validated"


def test_reversal_requires_separate_validation():
    report = {
        "decision": "LONG",
        "advanced_entry": {
            "gates": {"pullback": True, "candle_closes": True, "liquidity_sweep": True},
            "steps": {"1_market_regime": {"regime": "reversal"}},
            "ok": True,
        },
        "candle_entry": {
            "ok": True,
            "gates": {
                "pullback_zone": True,
                "pressure_fade": True,
                "candle_confirm": True,
            },
        },
    }
    ede = run_entry_decision_engine(
        report,
        decision="LONG",
        paper_mode=True,
        live_mode=False,
        strategy_validation={
            "counter_trend": {
                **default_validation("counter_trend"),
                "id": "counter_trend",
                "validation_stage": "pending_backtest",
            }
        },
    )
    assert ede["setup_family"] == "reversal"
    assert ede["ok"] is False
    assert ede["primary"] == "reversal_strategy_not_validated"


def test_live_blocked_until_proven_better(tmp_path: Path):
    report = {
        "decision": "LONG",
        "advanced_entry": {
            "gates": {
                "pullback": True,
                "candle_closes": True,
                "liquidity_sweep": True,
                "regime": True,
                "entry_quality": True,
            },
            "steps": {"1_market_regime": {"regime": "trending"}},
            "ok": True,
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
    mgr = StrategyManager(data_dir=tmp_path)
    ede = run_entry_decision_engine(
        report,
        decision="LONG",
        paper_mode=False,
        live_mode=True,
        strategy_validation=mgr.validation_map(),
    )
    assert ede["ok"] is False
    assert ede["primary"] == "strategy_not_proven_vs_baseline"


def test_controlled_live_pilot_allows_pullback_without_full_proof(tmp_path: Path):
    report = {
        "decision": "LONG",
        "advanced_entry": {
            "gates": {
                "pullback": True,
                "candle_closes": True,
                "liquidity_sweep": False,
                "regime": True,
                "entry_quality": True,
            },
            "steps": {"1_market_regime": {"regime": "trending"}},
            "ok": True,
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
    mgr = StrategyManager(data_dir=tmp_path)
    ede = run_entry_decision_engine(
        report,
        decision="LONG",
        paper_mode=False,
        live_mode=True,
        controlled_live_pilot=True,
        strategy_validation=mgr.validation_map(),
    )
    assert ede["ok"] is True
    assert ede["controlled_live_pilot_authorized"] is True
    assert ede["setup_family"] == "pullback_continuation"


def test_baseline_compare_and_registry_defaults(tmp_path: Path):
    assert compare_to_baseline(
        {
            "net_profit": 5.0,
            "profit_factor": 1.8,
            "expectancy": 0.2,
            "maximum_drawdown_pct": 1.0,
            "trades": 25,
        },
        BASELINE_OLD_LOGIC,
    )["beats_baseline"] is True
    assert compare_to_baseline(
        {
            "net_profit": -0.5,
            "profit_factor": 0.9,
            "expectancy": -0.1,
            "maximum_drawdown_pct": 2.0,
            "trades": 25,
        },
        BASELINE_OLD_LOGIC,
    )["beats_baseline"] is False

    mgr = StrategyManager(data_dir=tmp_path)
    ids = {s["id"]: s for s in mgr.list_strategies()}
    assert "trend_pullback" in ids
    assert ids["trend_pullback"]["enabled"] is True
    assert ids["liquidity_reversal"]["enabled"] is True
    assert ids["range_trading"]["enabled"] is False
    assert ids["trend_following"]["enabled"] is False
    assert ids["momentum"]["enabled"] is False
    snap = mgr.snapshot()
    assert snap["rule"] == "live_only_if_full_proof_pack_beats_baseline"
    assert snap["baseline_old_logic"]["id"] == BASELINE_OLD_LOGIC["id"]
