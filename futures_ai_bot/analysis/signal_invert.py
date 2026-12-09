"""Invert trade side: analysis BUY → place SELL (and reverse).

Gates/analysis stay on the raw VBR side; only the live signal/place side flips.
SL%/TP% stay the same settings — recomputed for the flipped side from mark.
"""

from __future__ import annotations

from typing import Any, Literal

Side = Literal["BUY", "SELL"]


def flip_side(side: str | None) -> Side | None:
    if side == "BUY":
        return "SELL"
    if side == "SELL":
        return "BUY"
    return None


def flip_signal_id_side(signal_id: str | None) -> str | None:
    """Rewrite leading BUY:/SELL: on a signal id (consume/display)."""
    if not signal_id:
        return signal_id
    sid = str(signal_id)
    if sid.startswith("BUY:"):
        return "SELL:" + sid[4:]
    if sid.startswith("SELL:"):
        return "BUY:" + sid[5:]
    return sid


def fixed_sl_tp_for_side(
    *,
    side: Side,
    mark: float,
    stop_loss_pct: float,
    take_profit_pct: float,
) -> tuple[float | None, float | None]:
    """Same % rules as hub/live — applied to the (possibly inverted) side."""
    m = float(mark or 0)
    if m <= 0 or side not in {"BUY", "SELL"}:
        return None, None
    sl_pct = max(0.1, float(stop_loss_pct)) / 100.0
    tp_pct = max(0.1, float(take_profit_pct)) / 100.0
    if side == "BUY":
        return round(m * (1.0 - sl_pct), 8), round(m * (1.0 + tp_pct), 8)
    return round(m * (1.0 + sl_pct), 8), round(m * (1.0 - tp_pct), 8)


def invert_place_side(
    *,
    raw_side: str | None,
    mark: float,
    stop_loss_pct: float,
    take_profit_pct: float,
    signal_id: str | None = None,
) -> dict[str, Any]:
    """Return flipped place fields; no-op dict when side missing."""
    flipped = flip_side(raw_side)
    if flipped is None:
        return {
            "ok": False,
            "inverted": False,
            "raw_side": raw_side,
            "side": raw_side,
            "signal_id": signal_id,
            "sl": None,
            "tp": None,
        }
    sl, tp = fixed_sl_tp_for_side(
        side=flipped,
        mark=mark,
        stop_loss_pct=stop_loss_pct,
        take_profit_pct=take_profit_pct,
    )
    return {
        "ok": True,
        "inverted": True,
        "raw_side": raw_side,
        "side": flipped,
        "signal_id": flip_signal_id_side(signal_id),
        "raw_signal_id": signal_id,
        "sl": sl,
        "tp": tp,
        "notes": (f"signal_inverted_from_{raw_side}", f"place_side_{flipped}"),
    }
