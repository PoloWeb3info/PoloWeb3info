"""Chart-only CHoCH overlay — must not imply place-path."""

from __future__ import annotations

import json
from pathlib import Path

from futures_ai_bot.analysis.choch_chart import build_choch_chart_overlay

FIXTURES = Path(__file__).parent / "fixtures"


def test_choch_overlay_marks_events_and_stays_chart_only() -> None:
    rows = json.loads((FIXTURES / "structure_bearish_choch.json").read_text(encoding="utf-8"))[
        "candles"
    ]
    out = build_choch_chart_overlay(rows, pivot_n=2, max_events=3, place_confirm=False)
    assert out["chart_only"] is True
    assert out["place_path"] is False
    gated = build_choch_chart_overlay(rows, pivot_n=2, max_events=3, place_confirm=True)
    assert gated["place_path"] is True
    assert gated["chart_only"] is False
    assert any(m.get("text") == "CHoCH" for m in out["markers"])
    assert out["active"] is None or float(out["active"]["price"]) > 0
    for m in out["markers"]:
        assert m["kind"] == "choch"
        assert float(m["price"]) > 0
        assert m["time"] > 0
