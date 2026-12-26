"""Display-only chart analysis. No orders and no extra candle rules."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "trend_bot/static/app.js").read_text()
PAGE = (ROOT / "trend_bot/static/index.html").read_text()
ENGINE = (ROOT / "trend_bot/engine.py").read_text()
LIVE = (ROOT / "trend_bot/live.py").read_text()


def test_verdict_sits_above_the_candles():
    assert 'id="chartVerdict"' in PAGE
    assert PAGE.index('id="chartVerdict"') < PAGE.index('id="chart"')
    assert PAGE.index('id="chart"') < PAGE.index('id="chartPlan"')
    assert "renderChartVerdict" in SCRIPT
    assert "Next close" in SCRIPT
    assert "Possible setup, not a signal" in SCRIPT
    assert "No inside bar can form at the" in SCRIPT
    assert "function formingBar" in SCRIPT
    assert "function rangeBreak" in SCRIPT
    assert "A breakout still needs a closed candle." in SCRIPT
    assert "A pattern break still needs this candle to close" in SCRIPT
    assert "Price is outside the entry zone." in SCRIPT
    assert "Long entry zone" in SCRIPT
    assert "Short entry zone" in SCRIPT
    assert "No entry zone now." in SCRIPT
    assert "function restoreChartView" in SCRIPT
    assert "autoScale: false" in SCRIPT
    assert "A waiting breakout is not a failed one" in SCRIPT
    assert 'breakState === "PASS" || breakState === "FAIL"' in SCRIPT
    assert "start_time" in SCRIPT
    assert '"Possible " + name + " entry "' in SCRIPT
    assert '"ACTIVE " + name + " entry "' in SCRIPT


def test_no_inside_bar_marks_the_last_closed_candle():
    assert "function possibleMother" in SCRIPT
    assert "Possible mother high" in SCRIPT
    assert "Possible mother low" in SCRIPT
    assert "Must stay inside" in SCRIPT
    # Strict inside rule: the next high must be below, and the next low must be above.
    assert "High below" in SCRIPT and "low above" in SCRIPT


def test_two_hour_patterns_stay_on_the_page():
    assert 'patternTf === "2h"' in SCRIPT
    assert "closedFrameBars(bars, step)" in SCRIPT
    assert "7200" in SCRIPT
    assert "Analysis only, no orders." in SCRIPT
    assert "readChartPattern" not in ENGINE
    assert "readChartPattern" not in LIVE
    assert "chart_pattern" not in LIVE


def test_chart_display_does_not_place_orders():
    chart_fn = ENGINE.split("def _chart_live")[1].split("def state")[0]
    assert "save_setup" not in chart_fn
    assert "limit_ioc" not in chart_fn
    assert "open_trade" not in chart_fn
