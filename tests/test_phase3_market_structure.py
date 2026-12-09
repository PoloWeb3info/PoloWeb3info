from ai_futures_pro.analysis.structure import analyze_market_structure


def _zigzag(points: list[float], bars_per_leg: int = 5):
    """Build OHLC that prints clear swing highs/lows at each point."""
    h, l, c = [], [], []
    # start flat into first point
    px = points[0]
    for i in range(1, len(points)):
        target = points[i]
        for j in range(bars_per_leg):
            t = (j + 1) / bars_per_leg
            nxt = px + (target - px) * t
            if target >= px:
                high = max(px, nxt) + 0.05
                low = min(px, nxt) - 0.02
            else:
                high = max(px, nxt) + 0.02
                low = min(px, nxt) - 0.05
            h.append(high)
            l.append(low)
            c.append(nxt)
            px = nxt
    return h, l, c


def test_uptrend_has_hh_hl_and_bull_bias():
    # Classic HH/HL path: 100→110→105→120→112→130→122
    h, l, c = _zigzag([100, 110, 105, 120, 112, 130, 122, 140, 132])
    out = analyze_market_structure(h, l, c, left=2, right=2, swing_atr_mult=0.1)
    assert out["step"] == "3.2"
    assert out["status"] == "ok"
    assert out["flags"]["hh"] or "HH" in out["labels"]
    assert out["flags"]["hl"] or "HL" in out["labels"]
    assert out["bias"] in {"bullish", "range"}
    assert out["filters"]["break_buffer"] > 0
    assert out["atr"] > 0


def test_downtrend_leans_bearish():
    h, l, c = _zigzag([200, 180, 188, 160, 170, 140, 150, 120, 128])
    out = analyze_market_structure(h, l, c, left=2, right=2, swing_atr_mult=0.1)
    assert out["bias"] in {"bearish", "range"}
    assert out["flags"]["ll"] or "LL" in out["labels"]
    assert out["flags"]["lh"] or "LH" in out["labels"]


def test_choch_down_when_break_last_hl():
    # Bull zigzag then fail HH (LH) and break below last HL
    h, l, c = _zigzag(
        [100, 115, 108, 125, 112, 135, 118, 145, 128, 138, 100], bars_per_leg=6
    )
    out = analyze_market_structure(
        h, l, c, left=2, right=2, swing_atr_mult=0.1, break_atr_mult=0.05
    )
    assert out["event"] == "CHoCH_down"
    assert out["flags"]["choch"] is True
    assert out["flags"]["trend_reversal"] is True
    assert out["bias"] == "bearish"
    assert "trend_state" in out
    assert set(out["flags"]) >= {
        "hh",
        "hl",
        "lh",
        "ll",
        "bos",
        "choch",
        "trend_continuation",
        "trend_reversal",
        "range_market",
        "consolidation",
    }


def test_atr_filter_reduces_or_keeps_pivots():
    h, l, c = _zigzag([100, 130, 110, 150, 120, 170, 140, 190, 160])
    loose = analyze_market_structure(h, l, c, swing_atr_mult=0.05)
    tight = analyze_market_structure(h, l, c, swing_atr_mult=0.8)
    assert tight["filters"]["swing_count_raw"] <= loose["filters"]["swing_count_raw"] + 2
    assert tight["engine"] == "market_structure_v2"
    assert loose["filters"]["swing_count_labeled"] >= 1
