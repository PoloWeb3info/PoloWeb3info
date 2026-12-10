"""Step 5.3 — Trade Decision classification + output schema."""

from ai_futures_pro.decision.trade_decision import (
    THRESHOLDS,
    build_trade_decision,
    classify_setup_score,
)
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.candles.engine import CandleEngine


def test_classification_bands():
    assert classify_setup_score(88)["id"] == "strong_setup_candidate"
    assert classify_setup_score(80)["id"] == "qualified_setup"
    assert classify_setup_score(70)["id"] == "qualified_setup"
    assert classify_setup_score(65)["id"] == "watch_wait"
    assert classify_setup_score(40)["id"] == "no_trade"
    assert THRESHOLDS["strong_setup_min"] == 85
    assert THRESHOLDS["qualified_setup_min"] == 70
    assert THRESHOLDS["watch_wait_min"] == 60


def test_output_schema_shape_example_contract():
    td = build_trade_decision(
        {
            "symbol": "ETHUSDT",
            "decision": "LONG",
            "score": 88,
            "ai_score": {"total": 88},
            "last_close": 3500.0,
            "market_structure": {
                "bias": "bullish",
                "event": "CHoCH_up",
                "labels": ["HH", "HL", "HL"],
            },
            "confirmations": [{"ok": True}] * 3,
            "liquidity": {
                "entry_eligible": True,
                "sweeps": [{"side": "bullish_sweep"}],
            },
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": True},
            "analysis_on_closed_bars": True,
            "primary_candle_closed": True,
            "entry_candle_closed": True,
            "candle_behavior": {
                "location": {"zone": "demand", "near_demand": True},
                "psychology": {"rejection_down": True},
                "pattern_context": {
                    "usable": True,
                    "bias": "bull",
                    "zone": "demand",
                    "zone_aligned": True,
                    "primary": {"name": "Bullish Engulfing", "side": "bull"},
                },
            },
            "pattern_context": {
                "usable": True,
                "bias": "bull",
                "zone": "demand",
                "zone_aligned": True,
                "primary": {"name": "Bullish Engulfing", "side": "bull"},
            },
            "multi_timeframe": {
                "classification": {
                    "alignment": "aligned_trend",
                    "opportunity": "LONG",
                    "gates": {"setup_1h": "pullback"},
                    "narrative": ["1H Pullback", "15M CHoCH_up"],
                }
            },
            "technical": {"indicators": {"atr14": 35.0, "rsi14": 48.0, "ema21": 3490.0}},
            "risk_class": "standard",
            "signal_cancelled": False,
            "data_quality": {"cancel_signal": False},
        }
    )
    out = td["output"]
    assert set(out.keys()) == {
        "symbol",
        "decision",
        "setup_score",
        "market_trend",
        "entry_confirmation",
        "risk_reward",
        "invalidation",
        "reasons",
    }
    assert out["symbol"] == "ETHUSDT"
    assert out["decision"] == "LONG"
    assert out["setup_score"] == 88
    assert out["market_trend"] == "BULLISH"
    assert out["entry_confirmation"] is True
    assert out["risk_reward"] is not None and out["risk_reward"] > 0
    assert out["invalidation"] is not None
    assert isinstance(out["reasons"], list) and len(out["reasons"]) >= 1
    assert td["classification"] == "strong_setup_candidate"
    assert td["should_trade"] is True
    assert td["threshold_type"] == "initial_pending_backtest"


def test_hh_supply_marubozu_not_entry_confirm():
    from ai_futures_pro.decision.trade_decision import candle_entry_quality

    chase = candle_entry_quality(
        {
            "decision": "LONG",
            "structure": {
                "bias": "bullish",
                "event": "BOS_up",
                "trend_state": "continuation_bullish",
                "labels": ["HL", "HH", "HL", "HH"],
            },
            "pattern_context": {
                "usable": True,
                "bias": "bull",
                "zone": "supply",
                "zone_aligned": False,
                "primary": {"name": "Marubozu", "side": "bull"},
            },
            "candle_behavior": {
                "location": {"zone": "supply", "near_supply": True},
                "psychology": {"momentum": True, "rejection_down": False},
                "anatomy": {"side": "bull", "rejection_down": False},
            },
            "liquidity": {"entry_eligible": False, "touch_only_blocked": True, "sweeps": []},
        },
        "LONG",
    )
    assert chase["ok"] is False
    assert chase["reason"] == "long_chase_hh_supply"

    good = candle_entry_quality(
        {
            "decision": "LONG",
            "structure": {
                "bias": "bullish",
                "event": "CHoCH_up",
                "labels": ["HH", "HL", "HL"],
            },
            "pattern_context": {
                "usable": True,
                "bias": "bull",
                "zone": "demand",
                "zone_aligned": True,
                "primary": {"name": "Bullish Engulfing", "side": "bull"},
            },
            "candle_behavior": {
                "location": {"zone": "demand", "near_demand": True},
                "psychology": {"rejection_down": True},
            },
            "multi_timeframe": {
                "classification": {
                    "gates": {"setup_1h": "pullback"},
                    "narrative": ["1H Pullback", "15M CHoCH_up"],
                }
            },
            "liquidity": {"entry_eligible": True, "sweeps": [{"side": "bullish_sweep"}]},
        },
        "LONG",
    )
    assert good["ok"] is True
    assert good["confirm"] in {"rejection_down", "Bullish Engulfing", "bullish_sweep", "CHOCH_UP"}
    assert good.get("gates", {}).get("pullback_zone") is True
    assert good.get("gates", {}).get("pressure_fade") is True
    assert good.get("gates", {}).get("candle_confirm") is True


def test_trend_alone_not_entry_needs_pullback_pressure_candle():
    """Uptrend/downtrend bias ≠ entry — need zone + pressure fade + candle."""
    from ai_futures_pro.decision.trade_decision import candle_entry_quality

    # Uptrend continuation mid-range, no pullback/pressure/candle
    trend_only = candle_entry_quality(
        {
            "decision": "LONG",
            "last_close": 100.0,
            "structure": {
                "bias": "bullish",
                "event": "BOS_up",
                "trend_state": "continuation_bullish",
                "labels": ["HL", "HH", "HL", "HH"],
            },
            "pattern_context": {
                "usable": True,
                "bias": "bull",
                "zone": "mid_range",
                "zone_aligned": True,
                "primary": {"name": "Marubozu", "side": "bull"},
            },
            "candle_behavior": {
                "location": {"zone": "mid_range"},
                "psychology": {"momentum": True, "rejection_down": False},
                "anatomy": {"side": "bull", "rejection_down": False},
            },
            "order_flow": {"buy_pressure": False},
            "liquidity": {"sweeps": []},
            "technical": {"indicators": {"ema21": 90.0, "atr14": 1.0}},
        },
        "LONG",
    )
    assert trend_only["ok"] is False
    assert trend_only["reason"] in {
        "long_wait_pullback_to_support_ema_structure",
        "long_wait_selling_pressure_fade",
        "long_no_entry_candle_confirm",
        "long_chase_hh_supply",
    }

    # At demand after pullback but selling pressure still active, weak candle
    no_fade = candle_entry_quality(
        {
            "decision": "LONG",
            "last_close": 100.0,
            "structure": {
                "bias": "bullish",
                "event": "BOS_up",
                "labels": ["HH", "HL", "HL"],
            },
            "pattern_context": {
                "usable": False,
                "bias": "bull",
                "zone": "demand",
                "primary": {"name": "Doji", "side": "neutral"},
            },
            "candle_behavior": {
                "location": {"zone": "demand", "near_demand": True},
                "psychology": {"rejection_down": False},
                "anatomy": {"rejection_down": False},
            },
            "multi_timeframe": {
                "classification": {
                    "gates": {"setup_1h": "pullback"},
                    "narrative": ["1H Pullback"],
                }
            },
            "order_flow": {"buy_pressure": False, "cvd_slope": "down"},
            "liquidity": {"sweeps": []},
            "technical": {"indicators": {"ema21": 100.2, "atr14": 1.0}},
        },
        "LONG",
    )
    assert no_fade["ok"] is False
    assert no_fade["gates"]["pullback_zone"] is True
    assert no_fade["reason"] in {
        "long_wait_selling_pressure_fade",
        "long_no_entry_candle_confirm",
    }

    # Full 3-gate LONG pullback entry
    full = candle_entry_quality(
        {
            "decision": "LONG",
            "last_close": 100.0,
            "structure": {
                "bias": "bullish",
                "event": "CHoCH_up",
                "labels": ["HH", "HL", "HL"],
            },
            "pattern_context": {
                "usable": True,
                "bias": "bull",
                "zone": "demand",
                "zone_aligned": True,
                "primary": {"name": "Hammer", "side": "bull"},
            },
            "candle_behavior": {
                "location": {"zone": "demand", "near_demand": True},
                "psychology": {"rejection_down": True},
            },
            "multi_timeframe": {
                "classification": {
                    "gates": {"setup_1h": "pullback"},
                    "narrative": ["1H Pullback"],
                }
            },
            "order_flow": {"buy_pressure": True},
            "liquidity": {"entry_eligible": True, "sweeps": []},
            "technical": {"indicators": {"ema21": 100.1, "atr14": 1.0}},
        },
        "LONG",
    )
    assert full["ok"] is True
    assert full["reason"] == "long_pullback_entry"
    assert full["gates"] == {
        "pullback_zone": True,
        "pressure_fade": True,
        "candle_confirm": True,
    }

    # Downtrend SHORT without rally to supply — blocked
    short_chase = candle_entry_quality(
        {
            "decision": "SHORT",
            "last_close": 50.0,
            "structure": {
                "bias": "bearish",
                "event": "BOS_down",
                "trend_state": "continuation_bearish",
                "labels": ["LH", "LL", "LH", "LL"],
            },
            "pattern_context": {
                "usable": True,
                "bias": "bear",
                "zone": "demand",
                "primary": {"name": "Marubozu", "side": "bear"},
            },
            "candle_behavior": {
                "location": {"zone": "demand", "near_demand": True},
                "psychology": {"rejection_up": False},
            },
            "order_flow": {"buy_pressure": False},
            "liquidity": {"sweeps": []},
        },
        "SHORT",
    )
    assert short_chase["ok"] is False
    assert short_chase["reason"] == "short_chase_ll_demand"


def test_already_down_market_no_short_signal():
    """Market already extended low must not keep a SHORT signal label."""
    from ai_futures_pro.decision.trade_decision import (
        build_trade_decision,
        evaluate_trade_blocks,
    )

    blocks = evaluate_trade_blocks(
        {
            "decision": "SHORT",
            "last_close": 90.0,
            "technical": {"indicators": {"rsi14": 42.0, "ema21": 100.0, "atr14": 1.0}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": False},
            "candle_behavior": {"location": {"zone": "demand", "near_demand": True}},
            "market_structure": {"bias": "bearish", "labels": ["LH", "LL", "LL"]},
            "multi_timeframe": {
                "classification": {
                    "alignment": "aligned_trend",
                    "opportunity": "SHORT",
                    "gates": {"exec_5m": "bearish"},
                },
                "frames": {"1d": {"bias": "bearish"}, "5m": {"bias": "bearish"}},
            },
        },
        "SHORT",
        rr=2.5,
    )
    assert blocks["force_wait"] is True
    assert any(b["id"] == "price_extended_low" for b in blocks["blocks"])

    td = build_trade_decision(
        {
            "symbol": "DUMPUSDT",
            "decision": "SHORT",
            "ai_score": {"total": 78},
            "confirmations": [{"ok": True}] * 5,
            "last_close": 90.0,
            "technical": {"indicators": {"rsi14": 42.0, "ema21": 100.0, "atr14": 1.0}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": False},
            "candle_behavior": {
                "location": {"zone": "demand", "near_demand": True},
                "psychology": {"rejection_up": True},
            },
            "pattern_context": {
                "usable": True,
                "bias": "bear",
                "zone": "demand",
                "primary": {"name": "Marubozu", "side": "bear"},
            },
            "multi_timeframe": {
                "classification": {
                    "alignment": "aligned_trend",
                    "opportunity": "SHORT",
                    "gates": {"setup_1h": "pullback", "exec_5m": "bearish"},
                    "narrative": ["1D Bearish", "4H Bearish", "5M Bearish Entry"],
                },
                "frames": {"1d": {"bias": "bearish"}, "5m": {"bias": "bearish"}},
            },
            "market_structure": {
                "bias": "bearish",
                "labels": ["LH", "LL", "LL"],
                "event": "BOS_down",
            },
            "liquidity": {"entry_eligible": True, "sweeps": []},
            "_controlled_live_pilot": True,
            "_live_mode": True,
            "_paper_mode": False,
        }
    )
    assert td["decision"] == "WAIT"
    assert td["signal_side"] == "WAIT"
    assert td["should_trade"] is False
    assert any(
        b["id"] == "price_extended_low" for b in td["trade_blocks"]["blocks"]
    )


def test_xpl_mid_range_never_pullback_zone_pass():
    """XPL fault: mid_range + 1H Pullback / LH must not PASS pullback_zone."""
    from ai_futures_pro.decision.trade_decision import candle_entry_quality

    short_mid = candle_entry_quality(
        {
            "decision": "SHORT",
            "last_close": 0.42,
            "structure": {
                "bias": "bearish",
                "event": "CHoCH_down",
                "labels": ["LH", "LL", "LH"],
            },
            "pattern_context": {
                "usable": True,
                "bias": "bear",
                "zone": "mid_range",
                "zone_aligned": True,
                "primary": {"name": "Bearish Engulfing", "side": "bear"},
            },
            "candle_behavior": {
                "location": {"zone": "mid_range"},
                "psychology": {"rejection_up": True},
            },
            "multi_timeframe": {
                "classification": {
                    "gates": {"setup_1h": "pullback"},
                    "narrative": ["1H Pullback", "15M CHoCH_down"],
                }
            },
            "order_flow": {"buy_pressure": False},
            "liquidity": {"entry_eligible": True, "sweeps": []},
            "technical": {"indicators": {"ema21": 0.41, "atr14": 0.01}},
        },
        "SHORT",
    )
    assert short_mid["ok"] is False
    assert short_mid["gates"]["pullback_zone"] is False
    assert short_mid["reason"] == "short_wait_rally_to_resistance_ema_supply"

    # Explicit near_supply still allows mid_range label
    short_near = candle_entry_quality(
        {
            "decision": "SHORT",
            "last_close": 0.42,
            "structure": {
                "bias": "bearish",
                "event": "CHoCH_down",
                "labels": ["LH", "LL", "LH"],
            },
            "pattern_context": {
                "usable": True,
                "bias": "bear",
                "zone": "mid_range",
                "zone_aligned": True,
                "primary": {"name": "Bearish Engulfing", "side": "bear"},
            },
            "candle_behavior": {
                "location": {"zone": "mid_range", "near_supply": True},
                "psychology": {"rejection_up": True},
            },
            "multi_timeframe": {
                "classification": {
                    "gates": {"setup_1h": "pullback"},
                    "narrative": ["1H Pullback"],
                }
            },
            "order_flow": {"buy_pressure": False},
            "liquidity": {"entry_eligible": True, "sweeps": []},
            "technical": {"indicators": {"ema21": 0.42, "atr14": 0.01}},
        },
        "SHORT",
    )
    assert short_near["gates"]["pullback_zone"] is True


def test_xpl_5m_bullish_blocks_short_place():
    """XPL fault: 5M bullish must hard-block SHORT even if MTF said aligned."""
    from ai_futures_pro.decision.trade_decision import evaluate_trade_blocks

    blocked = evaluate_trade_blocks(
        {
            "decision": "SHORT",
            "last_close": 0.42,
            "technical": {"indicators": {"rsi14": 48.0, "ema21": 0.43, "atr14": 0.01}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": False},
            "candle_behavior": {"location": {"zone": "supply", "near_supply": True}},
            "multi_timeframe": {
                "classification": {
                    "alignment": "aligned_trend",
                    "opportunity": "SHORT",
                    "gates": {"exec_5m": "bullish"},
                },
                "frames": {
                    "1d": {"bias": "bearish"},
                    "4h": {"bias": "bearish"},
                    "5m": {"bias": "bullish"},
                },
            },
        },
        "SHORT",
        rr=2.5,
    )
    assert blocked["force_wait"] is True
    assert any(b["id"] == "ltf_5m_against_short" for b in blocked["blocks"])


def test_trade_block_filters_entry_only_never_reverse():
    from ai_futures_pro.decision.trade_decision import (
        evaluate_trade_blocks,
        build_trade_decision,
        TRADE_BLOCK,
    )

    assert TRADE_BLOCK["min_rr"] == 2.0

    # RSI overbought blocks LONG only — does not become SHORT
    ob = evaluate_trade_blocks(
        {
            "decision": "LONG",
            "last_close": 100.0,
            "technical": {"indicators": {"rsi14": 82.0, "ema21": 100.0, "atr14": 1.0}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": True},
            "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
        },
        "LONG",
        rr=2.5,
    )
    assert ob["ok"] is False
    assert ob["side_blocked"] == "LONG"
    assert ob["force_wait"] is False
    assert any(b["id"] == "rsi_overbought" for b in ob["blocks"])

    # RSI oversold blocks SHORT only — not a LONG signal
    os_ = evaluate_trade_blocks(
        {
            "decision": "SHORT",
            "last_close": 100.0,
            "technical": {"indicators": {"rsi14": 18.0, "ema21": 100.0, "atr14": 1.0}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": False},
            "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
        },
        "SHORT",
        rr=2.5,
    )
    assert os_["side_blocked"] == "SHORT"
    assert any(b["id"] == "rsi_oversold" for b in os_["blocks"])

    # RR < min Net RR → no trade / WAIT (Dynamic RR Upgrade 3)
    weak_rr = evaluate_trade_blocks(
        {
            "decision": "LONG",
            "last_close": 100.0,
            "technical": {"indicators": {"rsi14": 50.0, "ema21": 100.0, "atr14": 1.0}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": True},
            "multi_timeframe": {"classification": {"alignment": "aligned_trend"}},
        },
        "LONG",
        rr=1.25,
    )
    assert weak_rr["force_wait"] is True
    assert any(
        b["id"] in {"rr_below_1_to_2", "net_rr_below_min"} for b in weak_rr["blocks"]
    )

    # HTF conflict → WAIT
    htf = evaluate_trade_blocks(
        {
            "decision": "LONG",
            "last_close": 100.0,
            "technical": {"indicators": {"rsi14": 50.0, "ema21": 100.0, "atr14": 1.0}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": True},
            "multi_timeframe": {
                "classification": {
                    "alignment": "counter_trend",
                    "counter_trend": True,
                    "opportunity": "LONG",
                }
            },
        },
        "LONG",
        rr=2.5,
    )
    assert htf["force_wait"] is True
    assert any(b["id"] == "htf_conflict" for b in htf["blocks"])

    td = build_trade_decision(
        {
            "symbol": "Z",
            "decision": "LONG",
            "ai_score": {"total": 80},
            "confirmations": [{"ok": True}] * 5,
            "last_close": 100.0,
            "technical": {"indicators": {"rsi14": 80.0, "ema21": 99.0, "atr14": 1.0}},
            "volume": {"rel_volume": 1.5},
            "order_flow": {"buy_pressure": True},
            "candle_behavior": {
                "location": {"zone": "demand", "near_demand": True},
                "psychology": {"rejection_down": True},
            },
            "pattern_context": {
                "usable": True,
                "bias": "bull",
                "zone": "demand",
                "primary": {"name": "Hammer", "side": "bull"},
            },
            "multi_timeframe": {
                "classification": {
                    "alignment": "aligned_trend",
                    "gates": {"setup_1h": "pullback"},
                    "narrative": ["1H Pullback"],
                }
            },
            "market_structure": {"bias": "bullish", "labels": ["HL", "HL"], "event": "CHoCH_up"},
            "liquidity": {"entry_eligible": True, "sweeps": []},
        }
    )
    # RSI OB: keep filter — should_trade false; must NOT flip to SHORT
    assert td["decision"] in {"LONG", "WAIT"}
    assert td["decision"] != "SHORT"
    assert td["should_trade"] is False
    assert td["trade_blocks"]["side_blocked"] == "LONG" or td["decision"] == "WAIT"


def test_watch_and_no_trade_not_should_trade():
    watch = build_trade_decision(
        {
            "symbol": "X",
            "decision": "LONG",
            "ai_score": {"total": 68},
            "confirmations": [{"ok": True}] * 3,
            "market_structure": {"bias": "bullish"},
            "last_close": 10.0,
            "technical": {"indicators": {"atr14": 0.1}},
        }
    )
    assert watch["classification"] == "watch_wait"
    assert watch["should_trade"] is False

    none = build_trade_decision(
        {
            "symbol": "Y",
            "decision": "LONG",
            "ai_score": {"total": 40},
            "confirmations": [{"ok": True}] * 3,
            "last_close": 10.0,
        }
    )
    assert none["classification"] == "no_trade"
    assert none["should_trade"] is False


def test_decision_engine_exposes_trade_decision():
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(80):
        c = px + 0.25
        rows.append([t + i * 900_000, str(px), str(c + 0.2), str(px - 0.2), str(c), "40"])
        px = c
    series = CandleEngine().parse("BTCUSDT", "15m", rows)
    rep = AIDecisionEngine(min_confirmations=3).evaluate(series)
    assert rep["step"] in {"5.3", "5.4"}
    assert "trade_decision" in rep
    assert "classification" in rep
    out = rep["trade_decision"]["output"]
    assert out["symbol"] == "BTCUSDT"
    assert out["decision"] in {"LONG", "SHORT", "WAIT"}
    assert "setup_score" in out
    assert "market_trend" in out
    assert "entry_confirmation" in out
    assert "reasons" in out
    assert "classification_thresholds_pending_backtest" in rep["rules"]
