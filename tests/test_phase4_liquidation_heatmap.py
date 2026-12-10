from ai_futures_pro.futures_intel.heatmap import DISCLAIMER, build_liquidation_heatmap
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.decision.engine import AIDecisionEngine


def test_heatmap_example_shape_like_user_case():
    out = build_liquidation_heatmap(
        100.0,
        atr=1.0,
        highs=[101, 102, 103, 102.5],
        lows=[99, 98, 97, 97.5],
        bsl_level=103.0,
        ssl_level=97.0,
        structure={"bias": "bullish"},
        funding_rate=0.0,
        sweeps=[],
        structure_confirmation={"confirmed": False, "reasons": ["no_sweep"]},
    )
    assert out["step"] == "4.3"
    assert out["places_trade"] is False
    assert out["data_quality"]["is_real_exchange_liq_book"] is False
    assert out["example"]["current_price"] == 100.0
    assert out["example"]["upside_liquidity_zone"] == 103.0
    assert out["example"]["downside_liquidity_zone"] == 97.0
    assert "Estimated" in out["disclaimer"] or "Modelled" in out["disclaimer"] or "estimated" in out["disclaimer"].lower()
    assert DISCLAIMER in out["disclaimer"] or out["disclaimer"] == DISCLAIMER
    assert out["rule"] == "heatmap_estimated_not_real_liq_book"
    assert out["assessment"]["sweep_probability"] > 0
    assert out["nearest_up"]["price"] == 103.0
    assert out["nearest_down"]["price"] == 97.0


def test_heatmap_marks_coinglass_as_modelled():
    out = build_liquidation_heatmap(
        100.0,
        atr=1.0,
        highs=[102],
        lows=[98],
        bsl_level=102.0,
        ssl_level=98.0,
        coinglass_heatmap={"zones": [{"price": 104.0, "intensity": 0.9}]},
    )
    assert out["data_quality"]["estimated"] is True
    assert out["data_quality"]["is_real_exchange_liq_book"] is False
    assert any(z.get("source") == "coinglass_estimated" for z in out["zones_up"])


def test_reversal_ready_requires_sweep_and_structure():
    out = build_liquidation_heatmap(
        100.0,
        atr=1.0,
        highs=[103],
        lows=[97],
        bsl_level=103.0,
        ssl_level=97.0,
        sweeps=[{"side": "bullish_sweep", "level": 97.0}],
        structure_confirmation={"confirmed": True, "reasons": ["ssl_sweep+CHoCH_up"]},
    )
    assert out["reversal"]["sweep_detected"] is True
    assert out["reversal"]["reversal_ready"] is True


def test_decision_exposes_heatmap_layer():
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(80):
        o = px
        c = px + 0.2
        h = max(o, c) + 0.3
        l = min(o, c) - 0.3
        rows.append([t + i * 900_000, str(o), str(h), str(l), str(c), "100"])
        px = c
    series = CandleEngine().parse("BTCUSDT", "15m", rows)
    rep = AIDecisionEngine(min_confirmations=3).evaluate(series)
    assert "4.3" in rep["steps"]
    assert rep["step"] in {"4.3", "4.4", "5", "5.1", "5.2", "5.3", "5.4"}
    heat = rep["liquidation_heatmap"]
    assert heat["places_trade"] is False
    assert heat["data_quality"]["is_real_exchange_liq_book"] is False
    assert "heatmap_estimated_not_real_liq_book" in rep["rules"]
    assert "liquidation_heatmap" in (rep.get("layers") or {})
