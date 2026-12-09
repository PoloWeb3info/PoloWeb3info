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
    require_hh_ll: bool = True,
) -> dict[str, Any]:
    """Return CHoCH markers + levels. When place_confirm, used as VBR AND-gate.

    Chart labels include the broken swing's HH/HL/LH/LL. Place path only treats
    CHoCH on HH (bull/BUY) or LL (bear/SELL) as confirming when require_hh_ll.
    """
    if len(candles) < max(12, pivot_n * 2 + 5):
        return {
            "chart_only": not place_confirm,
            "place_path": bool(place_confirm),
            "require_hh_ll": bool(require_hh_ll),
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
        lab = str(e.structure_label or "").upper() or None
        place_ok = (lab == "HH" and bull) or (lab == "LL" and not bull)
        if require_hh_ll and not place_ok:
            # Still draw, but muted — not a place-qualifying CHoCH
            color = "#64748b"
            text = f"{lab}" if lab else "CHoCH"
        elif lab == "HH":
            color = "#22d3ee" if bull else "#c084fc"
            text = "HH ↑"
        elif lab == "LL":
            color = "#c084fc" if not bull else "#22d3ee"
            text = "LL ↓"
        else:
            color = "#22d3ee" if bull else "#c084fc"
            text = f"CHoCH {lab}" if lab else "CHoCH"
        markers.append(
            {
                "time": t,
                "price": level,
                "level": level,
                "text": text,
                "shape": "arrowUp" if bull else "arrowDown",
                "color": color,
                "position": "belowBar" if bull else "aboveBar",
                "kind": "choch",
                "side": side,
                "direction": e.direction,
                "note": e.note,
                "structure_label": lab,
                "place_ok": bool(place_ok) if require_hh_ll else True,
            }
        )
        levels.append(
            {
                "price": level,
                "time": t,
                "side": side,
                "direction": e.direction,
                "title": text,
                "structure_label": lab,
                "place_ok": bool(place_ok) if require_hh_ll else True,
            }
        )

    last = snap.last_event
    # Prefer newest place-ok CHoCH for active dashed line when gate on
    active = None
    if levels:
        if require_hh_ll:
            ok_levels = [lv for lv in levels if lv.get("place_ok")]
            active = ok_levels[-1] if ok_levels else levels[-1]
        else:
            active = levels[-1]

    return {
        "chart_only": not place_confirm,
        "place_path": bool(place_confirm),
        "require_hh_ll": bool(require_hh_ll),
        "character": snap.character,
        "markers": markers,
        "levels": levels,
        "active": active,
        "last_event": last.as_dict() if last is not None else None,
        "events": [e.as_dict() for e in recent],
        # Expose swings so chart/UI can show same HH/LL series as VBR
        "swings": [s.as_dict() for s in snap.swings[-24:]],
    }


def choch_confirms_vbr_side(
    choch_overlay: dict[str, Any] | None,
    *,
    side: Side,
    break_time: int | None = None,
    max_age_sec: int | None = None,
    now_ts: float | None = None,
    require_hh_ll: bool = True,
) -> dict[str, Any]:
    """Same-side CHoCH level required to confirm a VBR place.

    When require_hh_ll: BUY needs CHoCH on HH; SELL needs CHoCH on LL.
    Uses the newest qualifying CHoCH in overlay.events / active.
    """
    want = "bullish" if side == "BUY" else "bearish"
    want_side: Side = side
    want_lab = "HH" if side == "BUY" else "LL"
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
                "structure_label": active.get("structure_label"),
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
        lab = str(e.get("structure_label") or "").upper() or None
        ranked.append(
            {
                **e,
                "_t": t,
                "_side": e_side,
                "_lab": lab,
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
                    "_lab": str(active.get("structure_label") or "").upper() or None,
                    "level": float(active.get("price") or 0),
                    "direction": "bullish" if e_side == "BUY" else "bearish",
                }
            )

    if not ranked:
        return {
            "ok": False,
            "reason": "missing_choch_confirm",
            "want": want,
            "want_structure": want_lab if require_hh_ll else None,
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

    # Newest print wins character: older opposite-side CHoCH must not confirm.
    newest = max(ranked, key=lambda x: int(x.get("_t") or 0))
    if _fresh(newest) and newest.get("_side") != want_side:
        t = int(newest.get("_t") or 0)
        return {
            "ok": False,
            "reason": "choch_against_side",
            "want": want,
            "want_structure": want_lab if require_hh_ll else None,
            "level": float(newest.get("level") or 0) or None,
            "time": t if t > 0 else None,
            "direction": newest.get("direction"),
            "side": newest.get("_side"),
            "structure_label": newest.get("_lab"),
        }

    same = [e for e in ranked if e.get("_side") == want_side and _fresh(e)]
    if require_hh_ll:
        same_hh_ll = [e for e in same if e.get("_lab") == want_lab]
        if same and not same_hh_ll:
            best_bad = max(same, key=lambda x: int(x.get("_t") or 0))
            t = int(best_bad.get("_t") or 0)
            lab = best_bad.get("_lab") or "swing"
            return {
                "ok": False,
                "reason": "choch_level_not_hh" if want_side == "BUY" else "choch_level_not_ll",
                "want": want,
                "want_structure": want_lab,
                "level": float(best_bad.get("level") or 0) or None,
                "time": t if t > 0 else None,
                "direction": best_bad.get("direction"),
                "side": want_side,
                "structure_label": lab,
            }
        same = same_hh_ll

    if same:
        best = max(same, key=lambda x: int(x.get("_t") or 0))
        t = int(best.get("_t") or 0)
        return {
            "ok": True,
            "reason": "choch_level_confirmed",
            "want": want,
            "want_structure": want_lab if require_hh_ll else None,
            "level": float(best.get("level") or 0) or None,
            "time": t if t > 0 else None,
            "direction": want,
            "side": want_side,
            "structure_label": best.get("_lab"),
        }

    # No same-side confirm — explain via newest print
    best = max(ranked, key=lambda x: int(x.get("_t") or 0))
    t = int(best.get("_t") or 0)
    if best.get("_side") != want_side:
        return {
            "ok": False,
            "reason": "choch_against_side",
            "want": want,
            "want_structure": want_lab if require_hh_ll else None,
            "level": float(best.get("level") or 0) or None,
            "time": t if t > 0 else None,
            "direction": best.get("direction"),
            "side": best.get("_side"),
            "structure_label": best.get("_lab"),
        }
    return {
        "ok": False,
        "reason": "choch_confirm_stale",
        "want": want,
        "want_structure": want_lab if require_hh_ll else None,
        "level": float(best.get("level") or 0) or None,
        "time": t if t > 0 else None,
        "structure_label": best.get("_lab"),
    }
