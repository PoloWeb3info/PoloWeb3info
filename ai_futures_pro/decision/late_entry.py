"""Upgrade 2 — Late Entry Protection.

Blocks chasing after price has already moved. Pullback + confirmation can
re-open eligibility; missed setups must not FOMO re-enter mid-impulse.
"""

from __future__ import annotations

import time
from typing import Any

ENGINE_NAME = "late_entry_protection_v1"

# ATR-based thresholds (initial — validate via backtest before trusting live)
LATE_ENTRY = {
    "soft_extend_atr": 1.5,  # late without fresh pullback+confirm
    "hard_extend_atr": 2.5,  # always late even with confirm
    "min_room_to_sr_atr": 0.75,  # remaining distance to opposing S/R
    "candle_move_frac_of_atr": 0.65,  # bar already spent this much of ATR in trend dir
    "candle_body_progress": 0.70,  # body already used ≥70% of bar range with trend
    "pullback_zone_band_atr": 0.60,  # near-base band for fresh pullback
}


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _layers(report: dict[str, Any]) -> dict[str, Any]:
    return report.get("layers") if isinstance(report.get("layers"), dict) else {}


def _atr_last(report: dict[str, Any]) -> tuple[float | None, float | None]:
    tech = report.get("technical") or _layers(report).get("technical") or {}
    ind = tech.get("indicators") or tech
    last = _f(report.get("last_close"))
    atr = _f(ind.get("atr14")) or _f((report.get("volatility") or {}).get("atr"))
    if (atr is None or atr <= 0) and last:
        atr = abs(last) * 0.01
    return atr, last


def _ema_levels(report: dict[str, Any]) -> list[tuple[str, float]]:
    tech = report.get("technical") or _layers(report).get("technical") or {}
    ind = tech.get("indicators") or tech
    mom = (
        report.get("momentum")
        or (_layers(report).get("technical") or {}).get("momentum")
        or {}
    )
    out: list[tuple[str, float]] = []
    for key in ("ema9", "ema20", "ema21", "ema50", "ema200"):
        v = _f(ind.get(key)) or _f(mom.get(key))
        if v is not None:
            out.append((key, v))
    return out


def _structure_levels(report: dict[str, Any]) -> dict[str, float | None]:
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or (_layers(report).get("price_action") or {}).get("structure")
        or {}
    )
    levels = ms.get("levels") if isinstance(ms.get("levels"), dict) else {}
    return {
        "last_hh": _f(levels.get("last_hh")),
        "last_hl": _f(levels.get("last_hl")),
        "last_lh": _f(levels.get("last_lh")),
        "last_ll": _f(levels.get("last_ll")),
    }


def nearest_support_resistance(
    report: dict[str, Any], decision: str
) -> dict[str, Any]:
    """Nearest structural / EMA support (LONG) or resistance (SHORT) + opposing level."""
    atr, last = _atr_last(report)
    decision_u = (decision or "").upper()
    if last is None:
        return {
            "ok": False,
            "reason": "no_price",
            "support": None,
            "resistance": None,
            "nearest_base": None,
            "opposing": None,
        }

    struct = _structure_levels(report)
    emas = _ema_levels(report)
    supports: list[tuple[str, float]] = []
    resistances: list[tuple[str, float]] = []

    for name, px in (
        ("last_hl", struct.get("last_hl")),
        ("last_ll", struct.get("last_ll")),
    ):
        if px is not None and px <= last:
            supports.append((name, float(px)))
    for name, px in (
        ("last_lh", struct.get("last_lh")),
        ("last_hh", struct.get("last_hh")),
    ):
        if px is not None and px >= last:
            resistances.append((name, float(px)))

    for name, px in emas:
        if px <= last:
            supports.append((f"{name}_support", px))
        if px >= last:
            resistances.append((f"{name}_resistance", px))

    # Location zone proxies
    beh = report.get("candle_behavior") or _layers(report).get("candle_behavior") or {}
    loc = beh.get("location") or {}
    for key, label, bucket in (
        ("swing_low", "loc_swing_low", supports),
        ("demand", "loc_demand", supports),
        ("swing_high", "loc_swing_high", resistances),
        ("supply", "loc_supply", resistances),
    ):
        px = _f(loc.get(key))
        if px is None:
            continue
        if bucket is supports and px <= last:
            bucket.append((label, px))
        elif bucket is resistances and px >= last:
            bucket.append((label, px))

    nearest_sup = max(supports, key=lambda kv: kv[1]) if supports else None
    nearest_res = min(resistances, key=lambda kv: kv[1]) if resistances else None

    if decision_u == "LONG":
        base = nearest_sup
        opposing = nearest_res
    elif decision_u == "SHORT":
        base = nearest_res
        opposing = nearest_sup
    else:
        base = None
        opposing = None

    dist_base = abs(last - base[1]) if base else None
    dist_opp = abs(opposing[1] - last) if opposing else None
    room_atr = (dist_opp / atr) if dist_opp is not None and atr and atr > 0 else None
    base_atr = (dist_base / atr) if dist_base is not None and atr and atr > 0 else None

    return {
        "ok": True,
        "last": last,
        "atr": atr,
        "support": {"name": nearest_sup[0], "price": nearest_sup[1]} if nearest_sup else None,
        "resistance": (
            {"name": nearest_res[0], "price": nearest_res[1]} if nearest_res else None
        ),
        "nearest_base": {"name": base[0], "price": base[1]} if base else None,
        "opposing": {"name": opposing[0], "price": opposing[1]} if opposing else None,
        "distance_to_base": round(dist_base, 8) if dist_base is not None else None,
        "distance_to_opposing": round(dist_opp, 8) if dist_opp is not None else None,
        "base_extension_atr": round(base_atr, 4) if base_atr is not None else None,
        "room_to_sr_atr": round(room_atr, 4) if room_atr is not None else None,
    }


def entry_extension_atr(report: dict[str, Any], decision: str) -> dict[str, Any]:
    """How far price has already run from the pullback/base reference (ATR units)."""
    atr, last = _atr_last(report)
    decision_u = (decision or "").upper()
    sr = nearest_support_resistance(report, decision_u)
    ema = None
    for name, px in _ema_levels(report):
        if name in {"ema21", "ema20", "ema50", "ema9"}:
            ema = (name, px)
            break
    if ema is None and _ema_levels(report):
        ema = _ema_levels(report)[0]

    # Prefer structural base; fall back to EMA mid-line
    ref_name = None
    ref_px = None
    if sr.get("nearest_base"):
        ref_name = sr["nearest_base"]["name"]
        ref_px = float(sr["nearest_base"]["price"])
    elif ema is not None:
        ref_name, ref_px = ema[0], float(ema[1])

    extension = None
    signed = None
    if last is not None and ref_px is not None and atr and atr > 0:
        signed = (last - ref_px) / atr
        if decision_u == "SHORT":
            signed = (ref_px - last) / atr
        extension = abs(signed) if decision_u in {"LONG", "SHORT"} else abs(signed)

    soft = LATE_ENTRY["soft_extend_atr"]
    hard = LATE_ENTRY["hard_extend_atr"]
    soft_late = bool(extension is not None and extension >= soft)
    hard_late = bool(extension is not None and extension >= hard)

    return {
        "ok": extension is not None,
        "reference": ref_name,
        "reference_price": ref_px,
        "extension_atr": round(extension, 4) if extension is not None else None,
        "signed_extension_atr": round(signed, 4) if signed is not None else None,
        "soft_threshold": soft,
        "hard_threshold": hard,
        "soft_extended": soft_late,
        "hard_extended": hard_late,
        "sr": sr,
    }


def candle_move_progress(report: dict[str, Any], decision: str) -> dict[str, Any]:
    """If a large share of the bar already moved with trend → wait next confirmation."""
    atr, last = _atr_last(report)
    decision_u = (decision or "").upper()
    anat = (
        report.get("anatomy")
        or (report.get("candle_behavior") or {}).get("anatomy")
        or (_layers(report).get("candle_behavior") or {}).get("anatomy")
        or {}
    )
    o = _f(anat.get("open"))
    h = _f(anat.get("high"))
    l = _f(anat.get("low"))
    c = _f(anat.get("close") or last)
    body_frac = _f(anat.get("body_frac"))
    side = str(anat.get("side") or "").lower()
    rng = _f(anat.get("range"))
    if rng is None and h is not None and l is not None:
        rng = max(h - l, 0.0)

    trend_move = None
    if o is not None and c is not None:
        if decision_u == "LONG":
            trend_move = max(0.0, c - o)
        elif decision_u == "SHORT":
            trend_move = max(0.0, o - c)

    move_atr = (trend_move / atr) if trend_move is not None and atr and atr > 0 else None
    # Progress within the candle range toward trend close
    range_progress = None
    if rng and rng > 0 and o is not None and c is not None:
        if decision_u == "LONG":
            range_progress = max(0.0, min(1.0, (c - l) / rng)) if l is not None else None
        elif decision_u == "SHORT":
            range_progress = max(0.0, min(1.0, (h - c) / rng)) if h is not None else None

    forming = report.get("primary_candle_closed") is False or report.get(
        "entry_candle_closed"
    ) is False
    # Explicit forming flag
    if report.get("forming_candle") is True:
        forming = True

    large_atr_move = bool(
        move_atr is not None and move_atr >= LATE_ENTRY["candle_move_frac_of_atr"]
    )
    large_body = bool(
        body_frac is not None
        and body_frac >= LATE_ENTRY["candle_body_progress"]
        and (
            (decision_u == "LONG" and side in {"bull", "bullish"})
            or (decision_u == "SHORT" and side in {"bear", "bearish"})
        )
    )
    wait_next = bool(large_atr_move or large_body or (forming and large_atr_move))

    return {
        "ok": not wait_next,
        "trend_move": round(trend_move, 8) if trend_move is not None else None,
        "move_atr": round(move_atr, 4) if move_atr is not None else None,
        "body_frac": body_frac,
        "range_progress": round(range_progress, 4) if range_progress is not None else None,
        "forming": bool(forming),
        "side": side or None,
        "wait_next_confirmation": wait_next,
        "reason": "candle_already_mostly_moved" if wait_next else None,
        "thresholds": {
            "candle_move_frac_of_atr": LATE_ENTRY["candle_move_frac_of_atr"],
            "candle_body_progress": LATE_ENTRY["candle_body_progress"],
        },
    }


class MissedEntryTracker:
    """In-memory FOMO guard: once a setup is marked missed, no chase re-entry."""

    def __init__(self) -> None:
        self._missed: dict[str, dict[str, Any]] = {}

    @staticmethod
    def _key(symbol: str, side: str) -> str:
        return f"{str(symbol or '').upper()}:{str(side or '').upper()}"

    def mark_missed(
        self,
        symbol: str,
        side: str,
        *,
        reason: str,
        extension_atr: float | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        key = self._key(symbol, side)
        row = {
            "symbol": str(symbol or "").upper(),
            "side": str(side or "").upper(),
            "reason": reason,
            "extension_atr": extension_atr,
            "ts_ms": int(now_ms if now_ms is not None else time.time() * 1000),
            "cleared": False,
        }
        self._missed[key] = row
        return dict(row)

    def clear(self, symbol: str, side: str) -> None:
        self._missed.pop(self._key(symbol, side), None)

    def clear_on_fresh_pullback(self, symbol: str, side: str) -> None:
        """New pullback resets FOMO lock for that symbol/side."""
        self.clear(symbol, side)

    def status(self, symbol: str, side: str) -> dict[str, Any] | None:
        row = self._missed.get(self._key(symbol, side))
        return dict(row) if row else None

    def snapshot(self) -> list[dict[str, Any]]:
        return [dict(v) for v in self._missed.values()]


def _fresh_pullback_confirm(
    report: dict[str, Any],
    decision: str,
    *,
    candle: dict[str, Any] | None = None,
    extension: dict[str, Any] | None = None,
) -> dict[str, Any]:
    candle = candle or report.get("_candle_entry") or report.get("candle_entry") or {}
    gates = candle.get("gates") if isinstance(candle.get("gates"), dict) else {}
    pullback = bool(gates.get("pullback_zone") or candle.get("pullback_flag"))
    confirm = bool(gates.get("candle_confirm"))
    # Soft structure / MTF pullback
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    h1 = str((mtf.get("gates") or {}).get("setup_1h") or "")
    if h1 == "pullback":
        pullback = True
    ext = extension or entry_extension_atr(report, decision)
    near_base = False
    be = ext.get("extension_atr")
    if be is not None and be <= LATE_ENTRY["pullback_zone_band_atr"]:
        near_base = True
        pullback = True
    zone = str(
        ((report.get("candle_behavior") or {}).get("location") or {}).get("zone")
        or (report.get("pattern_context") or {}).get("zone")
        or ""
    ).lower()
    decision_u = (decision or "").upper()
    if decision_u == "LONG" and zone in {"demand", "compressed"}:
        pullback = True
        near_base = True
    if decision_u == "SHORT" and zone in {"supply", "compressed"}:
        pullback = True
        near_base = True

    ok = bool(pullback and confirm)
    return {
        "ok": ok,
        "pullback": pullback,
        "confirmation": confirm,
        "near_base": near_base,
        "zone": zone or None,
    }


def detect_missed_entry(
    report: dict[str, Any],
    decision: str,
    *,
    extension: dict[str, Any] | None = None,
    pullback_state: dict[str, Any] | None = None,
    tracker: MissedEntryTracker | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    """Missed the pullback window — do not FOMO chase the impulse."""
    decision_u = (decision or "").upper()
    symbol = symbol or str(report.get("symbol") or "")
    ext = extension or entry_extension_atr(report, decision_u)
    pb = pullback_state or _fresh_pullback_confirm(
        report, decision_u, extension=ext
    )
    tracked = tracker.status(symbol, decision_u) if tracker and symbol else None

    # Structural miss: extended away from base without pullback/confirm
    structural_miss = bool(
        ext.get("soft_extended")
        and not pb.get("ok")
        and not pb.get("near_base")
    )
    # Labels: HH while LONG without demand = already left the entry
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or (_layers(report).get("price_action") or {}).get("structure")
        or {}
    )
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-3:]]
    chase_label = (decision_u == "LONG" and "HH" in labels) or (
        decision_u == "SHORT" and "LL" in labels
    )
    if chase_label and ext.get("soft_extended") and not pb.get("ok"):
        structural_miss = True

    fomo_block = False
    reason = None
    if tracked and not tracked.get("cleared"):
        # Still locked until a fresh pullback+confirm
        if not pb.get("ok"):
            fomo_block = True
            reason = "missed_entry_fomo_blocked"
        else:
            if tracker is not None:
                tracker.clear_on_fresh_pullback(symbol, decision_u)
            tracked = None
    elif structural_miss:
        fomo_block = True
        reason = "missed_entry_price_already_ran"
        if tracker is not None and symbol:
            tracker.mark_missed(
                symbol,
                decision_u,
                reason=reason,
                extension_atr=ext.get("extension_atr"),
            )

    return {
        "missed": bool(structural_miss or (tracked and not pb.get("ok"))),
        "fomo_blocked": fomo_block,
        "reason": reason,
        "tracked": tracked,
        "structural_miss": structural_miss,
    }


def run_late_entry_protection(
    report: dict[str, Any] | None = None,
    *,
    decision: str | None = None,
    candle: dict[str, Any] | None = None,
    tracker: MissedEntryTracker | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    """Main Late Entry gate.

    Example LONG:
      - Trend UP + price already far → WAIT late_entry_block
      - Pullback + confirmation → eligible (if other gates pass)
    """
    rep = dict(report or {})
    decision_u = (decision or rep.get("decision") or "WAIT").upper()
    if decision_u not in {"LONG", "SHORT", "WAIT"}:
        decision_u = "WAIT"
    symbol = symbol or str(rep.get("symbol") or "")

    if decision_u == "WAIT":
        return {
            "ok": False,
            "engine": ENGINE_NAME,
            "decision": "WAIT",
            "status": "wait",
            "late": False,
            "eligible": False,
            "primary": "decision_wait",
            "blocks": [],
            "note": "Late Entry Protection idle — no side",
        }

    extension = entry_extension_atr(rep, decision_u)
    sr = extension.get("sr") or nearest_support_resistance(rep, decision_u)
    candle_prog = candle_move_progress(rep, decision_u)
    pullback_state = _fresh_pullback_confirm(
        rep, decision_u, candle=candle, extension=extension
    )
    missed = detect_missed_entry(
        rep,
        decision_u,
        extension=extension,
        pullback_state=pullback_state,
        tracker=tracker,
        symbol=symbol,
    )

    blocks: list[dict[str, Any]] = []

    # 1) Hard ATR extension — always block
    if extension.get("hard_extended"):
        blocks.append(
            {
                "id": "price_already_far_atr",
                "action": "WAIT",
                "detail": {
                    "extension_atr": extension.get("extension_atr"),
                    "hard": LATE_ENTRY["hard_extend_atr"],
                    "reference": extension.get("reference"),
                },
            }
        )

    # 2) Soft extension without pullback+confirm
    if extension.get("soft_extended") and not pullback_state.get("ok"):
        blocks.append(
            {
                "id": "late_entry_no_pullback_confirm",
                "action": "WAIT",
                "detail": {
                    "extension_atr": extension.get("extension_atr"),
                    "soft": LATE_ENTRY["soft_extend_atr"],
                    "pullback": pullback_state.get("pullback"),
                    "confirmation": pullback_state.get("confirmation"),
                },
            }
        )

    # 3) Remaining room to opposing S/R too small
    room = sr.get("room_to_sr_atr") if isinstance(sr, dict) else None
    if room is not None and room < LATE_ENTRY["min_room_to_sr_atr"]:
        blocks.append(
            {
                "id": "too_close_to_opposing_sr",
                "action": "WAIT",
                "detail": {
                    "room_to_sr_atr": room,
                    "min_room": LATE_ENTRY["min_room_to_sr_atr"],
                    "opposing": sr.get("opposing") if isinstance(sr, dict) else None,
                },
            }
        )

    # 4) Candle mostly already moved → wait next confirmation
    if candle_prog.get("wait_next_confirmation") and not pullback_state.get("ok"):
        blocks.append(
            {
                "id": "candle_already_mostly_moved",
                "action": "WAIT_NEXT_CONFIRMATION",
                "detail": {
                    "move_atr": candle_prog.get("move_atr"),
                    "body_frac": candle_prog.get("body_frac"),
                    "forming": candle_prog.get("forming"),
                },
            }
        )
    elif candle_prog.get("wait_next_confirmation") and extension.get("soft_extended"):
        # Even with prior confirm, a spent impulse candle is late
        blocks.append(
            {
                "id": "candle_impulse_spent",
                "action": "WAIT_NEXT_CONFIRMATION",
                "detail": {
                    "move_atr": candle_prog.get("move_atr"),
                    "body_frac": candle_prog.get("body_frac"),
                },
            }
        )

    # 5) Missed entry → no FOMO re-entry
    if missed.get("fomo_blocked"):
        blocks.append(
            {
                "id": "missed_entry_no_fomo",
                "action": "WAIT",
                "detail": {
                    "reason": missed.get("reason"),
                    "tracked": missed.get("tracked"),
                },
            }
        )

    # Fresh pullback+confirm clears soft late (hard/room/fomo still apply)
    if pullback_state.get("ok"):
        blocks = [
            b
            for b in blocks
            if b["id"]
            not in {
                "late_entry_no_pullback_confirm",
                "missed_entry_no_fomo",
            }
        ]
        if tracker is not None and symbol:
            tracker.clear_on_fresh_pullback(symbol, decision_u)

    late = len(blocks) > 0
    eligible = (not late) and bool(pullback_state.get("ok") or not extension.get("soft_extended"))
    # Without soft extension, still eligible on other gates even if pullback soft
    if not late and not extension.get("soft_extended"):
        eligible = True

    primary = blocks[0]["id"] if blocks else None
    status = "late_entry_block" if late else ("eligible" if eligible else "wait")

    return {
        "ok": not late,
        "engine": ENGINE_NAME,
        "decision": decision_u if not late else "WAIT",
        "side_bias": decision_u,
        "status": status,
        "late": late,
        "eligible": bool(eligible and not late),
        "primary": primary,
        "blocks": blocks,
        "extension": {
            "atr": extension.get("extension_atr"),
            "reference": extension.get("reference"),
            "reference_price": extension.get("reference_price"),
            "soft_extended": extension.get("soft_extended"),
            "hard_extended": extension.get("hard_extended"),
            "soft_threshold": LATE_ENTRY["soft_extend_atr"],
            "hard_threshold": LATE_ENTRY["hard_extend_atr"],
        },
        "nearest_sr": {
            "base": sr.get("nearest_base") if isinstance(sr, dict) else None,
            "opposing": sr.get("opposing") if isinstance(sr, dict) else None,
            "distance_to_base": sr.get("distance_to_base") if isinstance(sr, dict) else None,
            "room_to_sr_atr": sr.get("room_to_sr_atr") if isinstance(sr, dict) else None,
            "support": sr.get("support") if isinstance(sr, dict) else None,
            "resistance": sr.get("resistance") if isinstance(sr, dict) else None,
        },
        "candle_progress": candle_prog,
        "pullback_confirmation": pullback_state,
        "missed_entry": missed,
        "thresholds": dict(LATE_ENTRY),
        "rule": "late_entry_block_until_pullback_plus_confirmation",
        "note": (
            "Price already far → WAIT; pullback+confirmation → eligible; "
            "missed entry → no FOMO re-entry"
        ),
        "fills_invented": False,
        "example": {
            "long_trend_already_high": "WAIT — Late Entry Block",
            "long_pullback_plus_confirm": "Eligible — if other gates pass",
        },
    }
