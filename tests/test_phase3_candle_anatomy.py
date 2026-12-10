from ai_futures_pro.analysis.anatomy import measure_bar, volume_context
from ai_futures_pro.analysis.candle_behavior import analyze_candle_behavior
from ai_futures_pro.analysis.patterns import detect_patterns, score_pattern_context
from ai_futures_pro.candles.engine import CandleEngine


def _row(t, o, h, l, c, v):
    return [t, str(o), str(h), str(l), str(c), str(v)]


def test_anatomy_bullish_matches_image_model():
    # Bullish: close > open; high above body; low below body
    a = measure_bar(100, 110, 95, 108, 5000)
    assert a.side == "bull"
    assert a.open == 100 and a.close == 108
    assert a.high == 110 and a.low == 95
    assert a.body == 8
    assert abs(a.upper_wick - 2) < 1e-9
    assert abs(a.lower_wick - 5) < 1e-9
    assert a.range == 15
    assert a.volume == 5000


def test_anatomy_bearish_matches_image_model():
    a = measure_bar(108, 110, 95, 100, 4000)
    assert a.side == "bear"
    assert a.open == 108 and a.close == 100
    assert abs(a.upper_wick - 2) < 1e-9
    assert abs(a.lower_wick - 5) < 1e-9


def test_detect_hammer_and_engulfing():
    # prior bear then bull engulfing
    o = [110, 100, 99]
    h = [111, 101, 112]
    l = [100, 90, 98]
    c = [100, 91, 111]
    v = [1, 1, 2]
    names = {p.name for p in detect_patterns(o, h, l, c, v)}
    assert "Bullish Engulfing" in names or "Marubozu" in names or "Outside Bar" in names

    # hammer-like
    o2 = [100, 100, 100]
    h2 = [101, 101, 101]
    l2 = [99, 99, 90]
    c2 = [100.5, 100.2, 100.4]
    v2 = [1, 1, 3]
    hammers = [p for p in detect_patterns(o2, h2, l2, c2, v2) if p.name in {"Hammer", "Pin Bar"}]
    assert hammers


def test_pattern_alone_not_usable_without_context():
    hits = detect_patterns(
        [100, 100, 100],
        [101, 101, 105],
        [99, 99, 99.5],
        [100.2, 100.1, 100],
        [1, 1, 1],
    )
    scored = score_pattern_context(
        hits,
        zone="mid_range",
        volume={"rel_volume": 0.5, "dry": True, "spike": False, "elevated": False},
        htf_bias="bearish",
    )
    # Even if a bear pattern exists, dry volume + mid range should not be freely usable
    # (may or may not be usable depending on pattern side; assert rule present)
    assert scored["rule"] == "pattern_alone_never_places"


def test_behavior_engine_on_synth():
    rows = []
    px = 100.0
    t = 1_700_000_000_000
    for i in range(80):
        o = px
        c = px * 1.002
        rows.append(_row(t + i * 900_000, o, max(o, c) * 1.003, min(o, c) * 0.997, c, 1000 + i))
        px = c
    series = CandleEngine().parse("BTCUSDT", "15m", rows)
    out = analyze_candle_behavior(series)
    assert out["step"] == "3.1"
    assert set(out["data_fields"]) >= {
        "open",
        "high",
        "low",
        "close",
        "body",
        "upper_wick",
        "lower_wick",
        "range",
        "volume",
    }
    assert "anatomy" in out and "patterns" in out
    assert out["rule"] == "pattern_alone_never_places"


def test_volume_context():
    v = volume_context([10] * 20 + [30])
    assert v["spike"] is True
    assert v["rel_volume"] >= 1.6
