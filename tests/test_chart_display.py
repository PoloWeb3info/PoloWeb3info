"""The chart stays a candle chart. Zoom stays locked after a manual move."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (ROOT / "trend_bot/static/app.js").read_text()
PAGE = (ROOT / "trend_bot/static/index.html").read_text()
ENGINE = (ROOT / "trend_bot/engine.py").read_text()


def test_chart_keeps_stable_zoom_and_no_analysis():
    assert 'id="chart"' in PAGE
    assert "function restoreChartView" in SCRIPT
    assert "autoScale: false" in SCRIPT
    assert "chartVerdict" not in PAGE
    assert "analysis lines" not in PAGE
    assert "open_from_signal" not in ENGINE.split("def chart(")[1].split("def state(")[0]
