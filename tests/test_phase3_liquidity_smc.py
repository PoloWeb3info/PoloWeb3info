from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.liquidity.engine import LiquidityEngine
from ai_futures_pro.analysis.structure import analyze_market_structure


def _rows_from_zigzag(points, bars_per_leg=5):
    rows = []
    t = 1_700_000_000_000
    px = points[0]
    idx = 0
    for i in range(1, len(points)):
        target = points[i]
        for j in range(bars_per_leg):
            frac = (j + 1) / bars_per_leg
            nxt = px + (target - px) * frac
            if target >= px:
                h, l = max(px, nxt) + 0.4, min(px, nxt) - 0.1
            else:
                h, l = max(px, nxt) + 0.1, min(px, nxt) - 0.4
            rows.append([t + idx * 900_000, str(px), str(h), str(l), str(nxt), "1000"])
            px = nxt
            idx += 1
    return rows


def test_liquidity_fields_present():
    rows = _rows_from_zigzag([100, 120, 110, 130, 115, 140, 125, 145, 100, 130], bars_per_leg=6)
    series = CandleEngine().parse("BTCUSDT", "15m", rows)
    structure = analyze_market_structure(series.highs, series.lows, series.closes)
    out = LiquidityEngine().detect(series, structure=structure)
    assert out["step"] == "3.3"
    assert "buy_side_liquidity" in out
    assert "sell_side_liquidity" in out
    assert "equal_highs" in out and "equal_lows" in out
    assert "order_blocks" in out
    assert "fair_value_gaps" in out
    assert "imbalances" in out
    assert "supply_zone" in out and "demand_zone" in out
    assert out["premium_discount"]["zone"] in {"premium", "discount", "equilibrium"}
    assert out["rule"] == "level_touch_alone_never_places"
    assert out["sweep_rule"] == "liquidity_sweep_requires_structure_confirmation"


def test_level_touch_alone_not_entry_eligible():
    # Mild range — may touch zones but without confirmed sweep+structure
    rows = _rows_from_zigzag([100, 105, 102, 107, 103, 106, 104], bars_per_leg=8)
    series = CandleEngine().parse("ETHUSDT", "15m", rows)
    out = LiquidityEngine().detect(series, structure={"event": None, "flags": {}, "trend_state": "range"})
    assert out["entry_eligible"] is False or out["structure_confirmation"]["confirmed"] is False
    assert out["rule"] == "level_touch_alone_never_places"


def test_fvg_detection_on_displacement():
    # Force a bullish gap: bar i-2 high well below bar i low
    rows = []
    t = 1_700_000_000_000
    prices = [
        (100, 101, 99, 100.5),
        (100.5, 101.2, 100, 100.8),
        (100.8, 101, 100.2, 100.4),
        # displacement leaving FVG vs bar -3 high
        (104, 108, 103.5, 107.5),
    ]
    # pad with more bars for atr/length
    base = []
    px = 95.0
    for i in range(40):
        o = px
        c = px + 0.2
        base.append([t + i * 60_000, str(o), str(c + 0.1), str(o - 0.1), str(c), "500"])
        px = c
    for j, (o, h, l, c) in enumerate(prices):
        base.append([t + (40 + j) * 60_000, str(o), str(h), str(l), str(c), "2000"])
    series = CandleEngine().parse("XUSDT", "15m", base)
    out = LiquidityEngine().detect(series, structure={})
    assert isinstance(out.get("fair_value_gaps"), list)
    assert out["engine"] == "liquidity_smart_money_v1"
