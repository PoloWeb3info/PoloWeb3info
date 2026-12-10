from ai_futures_pro.analysis.multi_timeframe import (
    MTF_HIERARCHY,
    analyze_multi_timeframe,
    classify_mtf,
)
from ai_futures_pro.candles.engine import CandleEngine
from ai_futures_pro.decision.engine import AIDecisionEngine
from ai_futures_pro.risk.engine import RiskEngine


def _trend_rows(n=120, up=True, start=100.0, step=0.4):
    rows = []
    px = start
    t = 1_700_000_000_000
    for i in range(n):
        o = px
        c = px + step if up else px - step
        h = max(o, c) + abs(step) * 0.3
        l = min(o, c) - abs(step) * 0.3
        v = 1000 + (i % 5) * 40
        rows.append([t + i * 900_000, str(o), str(h), str(l), str(c), str(v)])
        px = c
    return rows


def test_hierarchy_roles():
    assert [r["tf"] for r in MTF_HIERARCHY] == ["1d", "4h", "1h", "15m", "5m"]
    assert MTF_HIERARCHY[0]["role"] == "macro_trend"
    assert MTF_HIERARCHY[-1]["role"] == "execution_timing"


def test_aligned_long_example():
    cls = classify_mtf(
        {
            "1d": {"bias": "bullish"},
            "4h": {"bias": "bullish"},
            "1h": {"bias": "bullish", "pullback": True},
            "15m": {"bias": "bullish", "structure_event": "CHoCH_up"},
            "5m": {"bias": "bullish"},
        }
    )
    assert cls["opportunity"] == "LONG"
    assert cls["alignment"] == "aligned_trend"
    assert cls["risk_class"] == "standard"
    assert cls["risk_size_mult"] == 1.0
    assert cls["example_match"] is True
    assert "1D Bullish" in cls["narrative"]
    assert "1H Pullback" in cls["narrative"]


def test_counter_trend_1d_bearish_4h_bullish():
    cls = classify_mtf(
        {
            "1d": {"bias": "bearish"},
            "4h": {"bias": "bullish"},
            "1h": {"bias": "bullish", "pullback": False},
            "15m": {"bias": "bullish", "structure_event": "CHoCH_up"},
            "5m": {"bias": "bullish"},
        }
    )
    assert cls["counter_trend"] is True
    assert cls["opportunity"] == "LONG"
    assert cls["alignment"] == "counter_trend"
    assert cls["risk_class"] == "counter_trend_elevated"
    assert cls["risk_size_mult"] == 0.35


def test_ltf_against_unified_htf_is_wait_not_place():
    """15m/5m bounce vs bearish 1D+4H must not become a LONG place side."""
    cls = classify_mtf(
        {
            "1d": {"bias": "bearish"},
            "4h": {"bias": "bearish"},
            "1h": {"bias": "bearish", "pullback": True},
            "15m": {"bias": "bullish", "structure_event": "BOS_up"},
            "5m": {"bias": "bullish"},
        }
    )
    assert cls["opportunity"] == "WAIT"
    assert cls["alignment"] == "ltf_against_htf"
    assert cls["risk_class"] == "none"
    assert cls["risk_size_mult"] == 0.0


def test_xpl_5m_bullish_never_aligned_short():
    """XPL fault: 1D/4H bearish + 15M CHoCH_down + 5M bullish must NOT be SHORT.

    Previously OR-logic let 15M CHoCH alone mark aligned_short while narrative
    still showed '5M Bullish Entry'.
    """
    cls = classify_mtf(
        {
            "1d": {"bias": "bearish"},
            "4h": {"bias": "bearish"},
            "1h": {"bias": "bearish", "pullback": True},
            "15m": {"bias": "bearish", "structure_event": "CHoCH_down"},
            "5m": {"bias": "bullish"},
        }
    )
    assert cls["opportunity"] == "WAIT"
    assert cls["alignment"] == "ltf_against_htf"
    assert cls["risk_class"] == "none"
    assert cls["risk_size_mult"] == 0.0
    assert "5M Bullish Entry" in cls["narrative"]
    assert cls["gates"]["exec_5m"] == "bullish"


def test_aligned_short_requires_5m_not_bullish():
    """Bearish stack with neutral/bearish 5M still may align SHORT."""
    ok = classify_mtf(
        {
            "1d": {"bias": "bearish"},
            "4h": {"bias": "bearish"},
            "1h": {"bias": "bearish", "pullback": True},
            "15m": {"bias": "bearish", "structure_event": "CHoCH_down"},
            "5m": {"bias": "bearish"},
        }
    )
    assert ok["opportunity"] == "SHORT"
    assert ok["alignment"] == "aligned_trend"

    soft = classify_mtf(
        {
            "1d": {"bias": "bearish"},
            "4h": {"bias": "bearish"},
            "1h": {"bias": "bearish", "pullback": True},
            "15m": {"bias": "bearish", "structure_event": "CHoCH_down"},
            "5m": {"bias": "unknown"},
        }
    )
    assert soft["opportunity"] == "SHORT"
    assert soft["alignment"] == "aligned_trend"


def test_analyze_multi_timeframe_stack():
    eng = CandleEngine()
    bull = eng.parse("BTCUSDT", "4h", _trend_rows(up=True))
    bear = eng.parse("BTCUSDT", "1d", _trend_rows(up=False, start=200.0))
    m15 = eng.parse("BTCUSDT", "15m", _trend_rows(up=True, start=150.0))
    h1 = eng.parse("BTCUSDT", "1h", _trend_rows(up=True, start=140.0, step=0.2))
    m5 = eng.parse("BTCUSDT", "5m", _trend_rows(up=True, start=160.0, step=0.1))
    out = analyze_multi_timeframe(
        {"1d": bear, "4h": bull, "1h": h1, "15m": m15, "5m": m5}
    )
    assert out["step"] == "3.5"
    assert out["engine"] == "multi_timeframe_v1"
    assert out["classification"]["counter_trend"] is True
    assert out["classification"]["risk_class"] == "counter_trend_elevated"
    assert out["rule"] == "counter_trend_gets_separate_risk_class"


def test_decision_exposes_mtf_layer():
    eng = CandleEngine()
    primary = eng.parse("ETHUSDT", "15m", _trend_rows(up=True))
    mtf = {
        "1d": eng.parse("ETHUSDT", "1d", _trend_rows(up=True, start=90.0)),
        "4h": eng.parse("ETHUSDT", "4h", _trend_rows(up=True, start=95.0)),
        "1h": eng.parse("ETHUSDT", "1h", _trend_rows(up=True, start=98.0, step=0.15)),
        "15m": primary,
        "5m": eng.parse("ETHUSDT", "5m", _trend_rows(up=True, start=100.0, step=0.05)),
    }
    rep = AIDecisionEngine(min_confirmations=3).evaluate(primary, mtf_series=mtf)
    assert "3.5" in rep["steps"]
    assert rep["step"] in {"3.5", "4.1", "4.2", "4.3", "4.4", "5", "5.1", "5.2", "5.3", "5.4"}
    assert "multi_timeframe" in rep["layers"]
    assert rep["multi_timeframe"]["classification"]["risk_class"] in {
        "standard",
        "reduced_size",
        "counter_trend_elevated",
        "none",
    }
    assert "counter_trend_gets_separate_risk_class" in rep["rules"]
    assert "risk_class" in rep


def test_risk_engine_counter_trend_sizing():
    risk = RiskEngine(capital=300.0, max_risk_per_trade_pct=1.0, max_notional_usdt=50.0)
    std = risk.evaluate_plan("LONG", 100.0, 98.0, [{"price": 104.0}], risk_class="standard", risk_size_mult=1.0)
    ct = risk.evaluate_plan(
        "LONG",
        100.0,
        98.0,
        [{"price": 104.0}],
        risk_class="counter_trend_elevated",
        risk_size_mult=0.35,
    )
    assert std["allowed"] is True
    assert std["min_rr"] == 1.2
    assert ct["min_rr"] == 1.8
    assert ct["sizing"]["notional"] < std["sizing"]["notional"]
    assert ct["risk_class"] == "counter_trend_elevated"
