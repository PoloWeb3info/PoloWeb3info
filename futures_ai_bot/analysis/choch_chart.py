"""Chart-only CHoCH overlay — never feeds the live place path."""

from __future__ import annotations

from typing import Any

from futures_ai_bot.structure.engine import analyze_structure


def _t_sec(raw: Any) -> int:
    t = int(raw or 0)
    if t > 10_000_000_000:
        t = t // 1000
    return t


def build_choch_chart_overlay(
    candles: list[dict[str, Any]],
    *,
    pivot_n: int = 3,
    min_break_pct: float = 0.0008,
    max_events: int = 3,
) -> dict[str, Any]:
    """Return CHoCH markers + levels for HUD only (place_path=False)."""
    if len(candles) < max(12, pivot_n * 2 + 5):
        return {
            "chart_only": True,
            "place_path": False,
            "character": "unknown",
            "markers": [],
            "levels": [],
            "active": None,
            "last_event": None,
            "events": [],
        }

    snap = analyze_structure(
        candles,
        pivot_n=int(pivot_n),
        break_mode="close",
        min_break_pct=float(min_break_pct),
    )
    chochs = [e for e in snap.events if e.event_type == "CHoCH"]
    recent = chochs[-max(1, int(max_events)) :]
    markers: list[dict[str, Any]] = []
    levels: list[dict[str, Any]] = []
    for e in recent:
        bull = e.direction == "bullish"
        t = _t_sec(e.open_time)
        level = float(e.level)
        side = "BUY" if bull else "SELL"
        markers.append(
            {
                "time": t,
                "price": level,
                "level": level,
                "text": "CHoCH",
                "shape": "arrowUp" if bull else "arrowDown",
                "color": "#22d3ee" if bull else "#c084fc",
                "position": "belowBar" if bull else "aboveBar",
                "kind": "choch",
                "side": side,
                "direction": e.direction,
                "note": e.note,
            }
        )
        levels.append(
            {
                "price": level,
                "time": t,
                "side": side,
                "direction": e.direction,
                "title": "CHoCH",
            }
        )

    last = snap.last_event
    return {
        "chart_only": True,
        "place_path": False,
        "character": snap.character,
        "markers": markers,
        "levels": levels,
        # Newest CHoCH level for the dashed price line
        "active": levels[-1] if levels else None,
        "last_event": last.as_dict() if last is not None else None,
        "events": [e.as_dict() for e in recent],
    }
