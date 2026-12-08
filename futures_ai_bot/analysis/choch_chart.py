"""CHoCH overlay for chart + optional VBR place confirmation (AND gate)."""

from __future__ import annotations

from typing import Any, Literal

from futures_ai_bot.structure.engine import analyze_structure

Side = Literal["BUY", "SELL"]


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
    place_confirm: bool = False,
) -> dict[str, Any]:
    """Return CHoCH markers + levels. When place_confirm, used as VBR AND-gate."""
    if len(candles) < max(12, pivot_n * 2 + 5):
        return {
            "chart_only": not place_confirm,
            "place_path": bool(place_confirm),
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
        "chart_only": not place_confirm,
        "place_path": bool(place_confirm),
        "character": snap.character,
        "markers": markers,
        "levels": levels,
        # Newest CHoCH level for the dashed price line
        "active": levels[-1] if levels else None,
        "last_event": last.as_dict() if last is not None else None,
        "events": [e.as_dict() for e in recent],
    }


def choch_confirms_vbr_side(
    choch_overlay: dict[str, Any] | None,
    *,
    side: Side,
    break_time: int | None = None,
    max_age_sec: int | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Same-side CHoCH level required to confirm a VBR place.

    Uses the newest CHoCH in overlay.events / active. Optional: CHoCH must not be
    older than max_age_sec, and should not occur long after the VBR break without
    matching side (we accept CHoCH before break or up to break+window).
    """
    want = "bullish" if side == "BUY" else "bearish"
    want_side: Side = side
    overlay = dict(choch_overlay or {})
    events = list(overlay.get("events") or [])
    active = overlay.get("active")
    if not events and active:
        events = [
            {
                "event_type": "CHoCH",
                "direction": active.get("direction"),
                "level": active.get("price"),
                "open_time": active.get("time"),
                "side": active.get("side"),
            }
        ]

    ranked: list[dict[str, Any]] = []
    for e in events:
        direction = str(e.get("direction") or "").lower()
        e_side = e.get("side")
        if e_side not in {"BUY", "SELL"}:
            e_side = "BUY" if direction == "bullish" else "SELL" if direction == "bearish" else None
        if e_side not in {"BUY", "SELL"}:
            continue
        t = _t_sec(e.get("open_time") or e.get("time"))
        ranked.append(
            {
                **e,
                "_t": t,
                "_side": e_side,
                "level": float(e.get("level") or e.get("price") or 0),
                "direction": "bullish" if e_side == "BUY" else "bearish",
            }
        )

    if not ranked and active and active.get("price") is not None:
        direction = str(active.get("direction") or "").lower()
        e_side = active.get("side")
        if e_side not in {"BUY", "SELL"}:
            e_side = "BUY" if direction == "bullish" else "SELL" if direction == "bearish" else None
        if e_side in {"BUY", "SELL"}:
            ranked.append(
                {
                    "_t": _t_sec(active.get("time")),
                    "_side": e_side,
                    "level": float(active.get("price") or 0),
                    "direction": "bullish" if e_side == "BUY" else "bearish",
                }
            )

    if not ranked:
        return {
            "ok": False,
            "reason": "missing_choch_confirm",
            "want": want,
            "level": None,
            "time": None,
        }

    def _fresh(e: dict[str, Any]) -> bool:
        t = int(e.get("_t") or 0)
        if t <= 0:
            return False
        if max_age_sec is not None and now_ts is not None:
            if float(now_ts) - float(t) > float(max_age_sec):
                return False
        if break_time is not None:
            br = _t_sec(break_time)
            # CHoCH may lead the break; ignore prints long after break
            if t > br + 2 * 86400:
                return False
        return True

    same = [e for e in ranked if e.get("_side") == want_side and _fresh(e)]
    if same:
        best = max(same, key=lambda x: int(x.get("_t") or 0))
        t = int(best.get("_t") or 0)
        return {
            "ok": True,
            "reason": "choch_level_confirmed",
            "want": want,
            "level": float(best.get("level") or 0) or None,
            "time": t if t > 0 else None,
            "direction": want,
            "side": want_side,
        }

    # No same-side confirm — explain via newest print
    best = max(ranked, key=lambda x: int(x.get("_t") or 0))
    t = int(best.get("_t") or 0)
    if best.get("_side") != want_side:
        return {
            "ok": False,
            "reason": "choch_against_side",
            "want": want,
            "level": float(best.get("level") or 0) or None,
            "time": t if t > 0 else None,
            "direction": best.get("direction"),
            "side": best.get("_side"),
        }
    return {
        "ok": False,
        "reason": "choch_confirm_stale",
        "want": want,
        "level": float(best.get("level") or 0) or None,
        "time": t if t > 0 else None,
    }
