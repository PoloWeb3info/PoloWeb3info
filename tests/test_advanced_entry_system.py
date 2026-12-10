"""Advanced Entry System — 6 gated steps."""

from ai_futures_pro.decision.advanced_entry import (
    detect_market_regime,
    detect_liquidity_sweep,
    detect_pullback,
    candle_close_confirmation,
    entry_quality_check,
    run_advanced_entry,
)


def test_regime_detection_classes():
    assert (
        detect_market_regime(
            {"market_structure": {"bias": "bullish", "trend_state": "continuation_bullish"}}
        )["regime"]
        == "trending"
    )
    assert (
        detect_market_regime(
            {"market_structure": {"bias": "range"}, "volatility": {"regime": "compression"}}
        )["regime"]
        == "ranging"
    )
    assert (
        detect_market_regime(
            {"market_structure": {"event": "CHoCH_up", "labels": ["HH", "LL"]}}
        )["regime"]
        == "reversal"
    )


def test_sweep_and_pullback_and_closed_candles():
    rep = {
        "decision": "LONG",
        "liquidity": {
            "entry_eligible": True,
            "sweeps": [{"side": "bullish_sweep", "level": 100}],
        },
        "multi_timeframe": {
            "classification": {
                "gates": {"setup_1h": "pullback"},
                "narrative": ["1H Pullback"],
            }
        },
        "market_structure": {"labels": ["HH", "HL", "HL"], "bias": "bullish"},
        "candle_behavior": {"location": {"zone": "demand", "near_demand": True}},
        "analysis_on_closed_bars": True,
        "primary_candle_closed": True,
        "entry_candle_closed": True,
    }
    assert detect_liquidity_sweep(rep, "LONG")["ok"] is True
    assert detect_pullback(rep, "LONG")["ok"] is True
    assert candle_close_confirmation(rep)["ok"] is True
    # Forming bar → block
    mid = dict(rep)
    mid["analysis_on_closed_bars"] = False
    mid["primary_candle_closed"] = False
    mid["entry_candle_closed"] = False
    assert candle_close_confirmation(mid)["ok"] is False
    assert candle_close_confirmation(mid)["reason"] == "wait_15m_5m_candle_close"


def test_entry_quality_rr_and_costs():
    q = entry_quality_check(
        {"last_close": 100.0, "technical": {"indicators": {"atr14": 1.0}}},
        "LONG",
        plan={
            "stop_loss": 99.0,
            "take_profits": [{"price": 102.0}],
        },
        spread_bps=2.0,
        slippage_bps=3.0,
    )
    assert q["gross_rr"] == 2.0
    assert q["ok"] is True
    assert q["net_rr"] is not None and q["net_rr"] < q["gross_rr"]

    weak = entry_quality_check(
        {"last_close": 100.0, "technical": {"indicators": {"atr14": 1.0}}},
        "LONG",
        plan={"stop_loss": 99.0, "take_profits": [{"price": 100.5}]},
    )
    assert weak["ok"] is False
    assert "rr_below_1_to_2" in weak["problems"]


def test_run_advanced_entry_all_pass_multi_entry():
    rep = {
        "decision": "LONG",
        "last_close": 100.0,
        "market_structure": {
            "bias": "bullish",
            "trend_state": "continuation_bullish",
            "labels": ["HH", "HL", "HL"],
            "event": "CHoCH_up",
        },
        "liquidity": {
            "entry_eligible": True,
            "sweeps": [{"side": "bullish_sweep"}],
        },
        "multi_timeframe": {
            "classification": {
                "gates": {"setup_1h": "pullback"},
                "narrative": ["1H Pullback"],
                "alignment": "aligned_trend",
            }
        },
        "candle_behavior": {"location": {"zone": "demand", "near_demand": True}},
        "technical": {"indicators": {"atr14": 1.0, "rsi14": 45.0, "ema21": 99.5}},
        "analysis_on_closed_bars": True,
        "primary_candle_closed": True,
        "entry_candle_closed": True,
    }
    plan = {"stop_loss": 99.0, "take_profits": [{"price": 102.0}]}
    out = run_advanced_entry(rep, decision="LONG", plan=plan)
    assert out["ok"] is True
    assert out["steps"]["6_execution"]["action"] == "multi_entry"
    assert all(out["gates"].values())

    # Missing sweep → WAIT
    bad = dict(rep)
    bad["liquidity"] = {"entry_eligible": False, "sweeps": []}
    out2 = run_advanced_entry(bad, decision="LONG", plan=plan)
    assert out2["ok"] is False
    assert out2["steps"]["6_execution"]["action"] == "WAIT"
