"""Upgrade 4 — Market Regime Engine (per-coin routing)."""

from ai_futures_pro.decision.market_regime import (
    REGIME_HIGH_VOL,
    REGIME_RANGING,
    REGIME_REVERSAL,
    REGIME_TRENDING,
    classify_regime,
    route_regime,
    run_market_regime_engine,
)
from ai_futures_pro.decision.adaptive_entry import select_family, run_adaptive_entry


def test_trending_routes_to_pullback():
    rep = {
        "symbol": "BTCUSDT",
        "last_close": 100.0,
        "market_structure": {
            "bias": "bullish",
            "regime": "continuation_up",
            "trend_state": "continuation_bull",
            "labels": ["HL", "HH", "HL"],
            "flags": {"trend_continuation": True},
        },
        "technical": {"indicators": {"atr14": 1.0, "adx14": 28.0}},
        "multi_timeframe": {
            "classification": {
                "alignment": "aligned_trend",
                "gates": {"macro_1d": "bullish", "primary_4h": "bullish"},
            }
        },
    }
    out = run_market_regime_engine(rep)
    assert out["regime"] == REGIME_TRENDING
    assert out["strategy"] == "pullback"
    assert out["strategy_family"] == "trend_pullback"
    assert out["action"] == "pullback_strategy"
    assert out["allow_entry"] is True
    assert out["risk_size_mult"] == 1.0


def test_ranging_routes_to_validated_range_and_blocks_live():
    rep = {
        "symbol": "ETHUSDT",
        "last_close": 100.0,
        "market_structure": {
            "bias": "range",
            "regime": "ranging",
            "labels": ["HH", "LL"],
            "flags": {"range_market": True},
        },
        "technical": {"indicators": {"atr14": 0.4, "adx14": 12.0}},
        "volatility": {"regime": "compression"},
    }
    paper = run_market_regime_engine(rep, live_mode=False)
    assert paper["regime"] == REGIME_RANGING
    assert paper["strategy"] == "validated_range"
    assert paper["allow_entry"] is True  # paper can attempt if other gates pass

    live = run_market_regime_engine(
        rep,
        live_mode=True,
        strategy_validation={
            "range_trading": {
                "validation_stage": "pending_backtest",
                "live_eligible": False,
            }
        },
    )
    assert live["allow_entry"] is False
    assert live["wait_reason"] == "ranging_strategy_not_validated"


def test_reversal_routes_to_reversal_confirmation():
    rep = {
        "symbol": "SOLUSDT",
        "last_close": 100.0,
        "market_structure": {
            "bias": "unknown",
            "event": "CHoCH_down",
            "trend_state": "reversal_bear",
            "labels": ["HH", "LL", "LH"],
            "flags": {"trend_reversal": True},
        },
        "technical": {"indicators": {"atr14": 1.2}},
        "liquidity": {"sweeps": [{"side": "bearish_sweep"}], "entry_eligible": True},
    }
    out = run_market_regime_engine(rep)
    assert out["regime"] == REGIME_REVERSAL
    assert out["strategy"] == "reversal_confirmation"
    assert out["strategy_family"] == "liquidity_reversal"
    assert out["allow_entry"] is True


def test_high_volatility_reduce_risk_wait():
    rep = {
        "symbol": "WIFUSDT",
        "last_close": 100.0,
        "market_structure": {"bias": "bullish", "labels": ["HH"]},
        "technical": {"indicators": {"atr14": 4.0}},  # 4% ATR
        "volatility": {"regime": "expansion"},
    }
    out = run_market_regime_engine(rep, allow_high_vol_sweep_exception=False)
    assert out["regime"] == REGIME_HIGH_VOL
    assert out["action"] == "reduce_risk_or_wait"
    assert out["allow_entry"] is False
    assert out["risk_size_mult"] <= 0.35
    assert out["wait_reason"] == "high_volatility_reduce_risk_wait"


def test_high_vol_with_sweep_exception_reduced_reversal():
    rep = {
        "symbol": "PEPEUSDT",
        "last_close": 100.0,
        "market_structure": {"bias": "bearish"},
        "technical": {"indicators": {"atr14": 4.0}},
        "volatility": {"regime": "extreme"},
        "liquidity": {"sweeps": [{"side": "bullish_sweep"}], "entry_eligible": True},
    }
    out = run_market_regime_engine(rep, allow_high_vol_sweep_exception=True)
    assert out["regime"] == REGIME_HIGH_VOL
    assert out["high_vol_sweep_exception"] is True
    assert out["allow_entry"] is True
    assert out["strategy_family"] == "liquidity_reversal"
    assert out["risk_size_mult"] == 0.35


def test_adaptive_select_family_follows_regime_route():
    rep = {
        "symbol": "BTCUSDT",
        "decision": "LONG",
        "last_close": 100.0,
        "market_structure": {
            "bias": "bullish",
            "regime": "continuation_up",
            "labels": ["HL", "HH"],
            "flags": {"trend_continuation": True},
        },
        "technical": {"indicators": {"atr14": 1.0, "adx14": 30}},
        "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
        "liquidity": {"sweeps": []},
        "analysis_on_closed_bars": True,
        "primary_candle_closed": True,
        "entry_candle_closed": True,
    }
    from ai_futures_pro.decision.advanced_entry import detect_market_regime

    regime = detect_market_regime(rep)
    selected = select_family(rep, "LONG", regime=regime, sweep={"ok": False})
    assert selected["family"] == "trend_pullback"
    assert selected["action"] == "pullback_strategy"


def test_adaptive_blocks_high_vol_wait():
    rep = {
        "symbol": "XYZUSDT",
        "decision": "LONG",
        "last_close": 50.0,
        "market_structure": {"bias": "bullish"},
        "technical": {"indicators": {"atr14": 2.0}},  # 4%
        "volatility": {"regime": "shock"},
        "liquidity": {"sweeps": []},
        "analysis_on_closed_bars": True,
        "primary_candle_closed": True,
        "entry_candle_closed": True,
    }
    out = run_adaptive_entry(rep, decision="LONG", live_mode=False, paper_mode=True)
    assert out["ok"] is False
    assert "high_volatility" in str(out.get("failed_step") or "")
    assert (out.get("market_regime") or {}).get("regime") == REGIME_HIGH_VOL


def test_classify_scores_prefer_explicit_range():
    c = classify_regime(
        {
            "last_close": 10.0,
            "market_structure": {"regime": "ranging", "bias": "range"},
            "technical": {"indicators": {"atr14": 0.05}},
        }
    )
    assert c["regime"] == REGIME_RANGING
    r = route_regime(REGIME_RANGING)
    assert r["strategy"] == "validated_range"
