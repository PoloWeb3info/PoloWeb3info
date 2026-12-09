"""Market structure engine: character, BOS, CHoCH, invalidation."""

from __future__ import annotations

from typing import Any, Iterable

from futures_ai_bot.structure.pivots import find_confirmed_pivots, label_swings
from futures_ai_bot.structure.types import (
    BreakMode,
    Candle,
    StructureCharacter,
    StructureEvent,
    StructureSnapshot,
    SwingLabel,
    SwingPoint,
)


def candles_from_rows(rows: Iterable[dict[str, Any]]) -> list[Candle]:
    return [Candle.from_dict(r) for r in rows]


def _broke_above(candle: Candle, level: float, mode: BreakMode, *, min_break: float = 0.0) -> bool:
    thresh = float(level) + max(0.0, float(min_break))
    if mode == "wick":
        return candle.high > thresh
    return candle.close > thresh


def _broke_below(candle: Candle, level: float, mode: BreakMode, *, min_break: float = 0.0) -> bool:
    thresh = float(level) - max(0.0, float(min_break))
    if mode == "wick":
        return candle.low < thresh
    return candle.close < thresh


def _min_break_distance(level: float, min_break_pct: float) -> float:
    """Require a meaningful pierce so micro wicks/closes don't spam BOS."""
    px = abs(float(level))
    pct = max(0.0, float(min_break_pct))
    return max(px * pct, 1e-8 if px > 0 else 0.0)


def _character_from_labels(swings: list[SwingPoint]) -> StructureCharacter:
    labels = [s.label for s in swings if s.label]
    if not labels:
        return "unknown"
    # Use the most recent up-to-4 labels for character.
    recent = labels[-4:]
    bull = sum(1 for x in recent if x in {"HH", "HL"})
    bear = sum(1 for x in recent if x in {"LH", "LL"})
    if bull >= 2 and bull > bear:
        return "bullish"
    if bear >= 2 and bear > bull:
        return "bearish"
    if bull == 0 and bear == 0:
        return "unknown"
    return "chop"


def _swing_label_at(
    swings: list[SwingPoint],
    price: float,
    *,
    kind: str | None = None,
) -> SwingLabel | None:
    """Newest swing label matching price (and optional high/low kind)."""
    label: SwingLabel | None = None
    px = float(price)
    tol = max(abs(px) * 1e-9, 1e-12)
    for s in swings:
        if kind is not None and s.kind != kind:
            continue
        if abs(float(s.price) - px) <= tol:
            label = s.label
    return label


def analyze_structure(
    candles: list[Candle] | list[dict[str, Any]],
    *,
    pivot_n: int = 3,
    break_mode: BreakMode = "close",
    min_break_pct: float = 0.0008,
) -> StructureSnapshot:
    """Analyze HH/HL/LH/LL character and emit BOS/CHoCH events.

    Breaks default to **close** acceptance. Wick-through alone does not count
    unless ``break_mode="wick"``.

    After a BOS, that side stays disarmed until a **new** swing pivot confirms
    (stops consecutive higher/lower closes from spamming BOS).
    """
    bars = (
        candles
        if candles and isinstance(candles[0], Candle)
        else candles_from_rows(candles)  # type: ignore[arg-type]
    )
    notes: list[str] = []
    raw = find_confirmed_pivots(bars, n=pivot_n)
    swings = label_swings(raw)
    if len(swings) < 2:
        notes.append("insufficient_swings")
        return StructureSnapshot(
            character="unknown",
            swings=tuple(swings),
            pivot_n=pivot_n,
            break_mode=break_mode,
            notes=tuple(notes),
        )

    # Walk chronologically: update active swing levels as pivots confirm, then
    # scan subsequent closes for structure events (no look-ahead past bar i).
    events: list[StructureEvent] = []
    character: StructureCharacter = "unknown"
    last_high: float | None = None
    last_low: float | None = None
    last_hl: float | None = None  # last higher-low price
    last_lh: float | None = None  # last lower-high price
    last_hh: float | None = None  # last higher-high (preferred CHoCH/VBR align)
    last_ll: float | None = None  # last lower-low
    # BOS arming: only one BOS per swing level until a new pivot refreshes it
    bos_high_armed = False
    bos_low_armed = False
    swing_i = 0

    start = swings[0].index
    for i in range(start, len(bars)):
        # Apply newly confirmed swings whose confirmation bar is <= i.
        # A pivot at index p confirms at bar p+n.
        while swing_i < len(swings) and (swings[swing_i].index + pivot_n) <= i:
            s = swings[swing_i]
            if s.kind == "high":
                last_high = s.price
                bos_high_armed = True  # new swing high → may BOS once
                if s.label == "LH":
                    last_lh = s.price
                if s.label == "HH":
                    last_hh = s.price
            else:
                last_low = s.price
                bos_low_armed = True  # new swing low → may BOS once
                if s.label == "HL":
                    last_hl = s.price
                if s.label == "LL":
                    last_ll = s.price
            character = _character_from_labels(swings[: swing_i + 1])
            swing_i += 1

        c = bars[i]
        # Need both sides to define structure events.
        if last_high is None or last_low is None:
            continue
        seen = swings[:swing_i]

        if character == "bullish":
            if bos_high_armed and _broke_above(
                c, last_high, break_mode, min_break=_min_break_distance(last_high, min_break_pct)
            ):
                events.append(
                    StructureEvent(
                        event_type="BOS",
                        direction="bullish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(last_high),
                        break_mode=break_mode,
                        note="close_above_swing_high"
                        if break_mode == "close"
                        else "wick_above_swing_high",
                        structure_label=_swing_label_at(seen, last_high, kind="high"),
                    )
                )
                # Disarm until a newer swing high confirms (no consecutive BOS spam).
                bos_high_armed = False
            # Prefer LL for bearish CHoCH (place-aligned); else HL / last_low for chart
            inv = (
                last_ll
                if last_ll is not None
                else last_hl
                if last_hl is not None
                else last_low
            )
            if inv is not None and _broke_below(
                c, inv, break_mode, min_break=_min_break_distance(inv, min_break_pct)
            ):
                lab = _swing_label_at(seen, inv, kind="low")
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bearish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(inv),
                        break_mode=break_mode,
                        note=(
                            "close_below_ll"
                            if lab == "LL"
                            else "close_below_hl"
                            if lab == "HL"
                            else "close_below_swing_low"
                        )
                        if break_mode == "close"
                        else "wick_below_swing_low",
                        structure_label=lab,
                    )
                )
                character = "bearish"
                last_lh = last_high
                # Fresh bearish phase: wait for swing low refresh before bearish BOS
                bos_low_armed = last_low is not None
        elif character == "bearish":
            if bos_low_armed and _broke_below(
                c, last_low, break_mode, min_break=_min_break_distance(last_low, min_break_pct)
            ):
                events.append(
                    StructureEvent(
                        event_type="BOS",
                        direction="bearish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(last_low),
                        break_mode=break_mode,
                        note="close_below_swing_low"
                        if break_mode == "close"
                        else "wick_below_swing_low",
                        structure_label=_swing_label_at(seen, last_low, kind="low"),
                    )
                )
                bos_low_armed = False
            # Prefer HH for bullish CHoCH (place-aligned); else LH / last_high for chart
            inv = (
                last_hh
                if last_hh is not None
                else last_lh
                if last_lh is not None
                else last_high
            )
            if inv is not None and _broke_above(
                c, inv, break_mode, min_break=_min_break_distance(inv, min_break_pct)
            ):
                lab = _swing_label_at(seen, inv, kind="high")
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bullish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(inv),
                        break_mode=break_mode,
                        note=(
                            "close_above_hh"
                            if lab == "HH"
                            else "close_above_lh"
                            if lab == "LH"
                            else "close_above_swing_high"
                        )
                        if break_mode == "close"
                        else "wick_above_swing_high",
                        structure_label=lab,
                    )
                )
                character = "bullish"
                last_hl = last_low
                bos_high_armed = last_high is not None
        else:
            # Chop / unknown: prefer HH up / LL down for place-aligned CHoCH seed
            up_lvl = last_hh if last_hh is not None else last_high
            dn_lvl = last_ll if last_ll is not None else last_low
            up = _broke_above(
                c, up_lvl, break_mode, min_break=_min_break_distance(up_lvl, min_break_pct)
            )
            dn = _broke_below(
                c, dn_lvl, break_mode, min_break=_min_break_distance(dn_lvl, min_break_pct)
            )
            if up and dn:
                notes.append(f"ambiguous_break_at_{i}")
            elif up:
                lab = _swing_label_at(seen, up_lvl, kind="high")
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bullish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(up_lvl),
                        break_mode=break_mode,
                        note="break_up_from_unclear",
                        structure_label=lab,
                    )
                )
                character = "bullish"
                bos_high_armed = False  # this break already consumed the level
            elif dn:
                lab = _swing_label_at(seen, dn_lvl, kind="low")
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bearish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(dn_lvl),
                        break_mode=break_mode,
                        note="break_down_from_unclear",
                        structure_label=lab,
                    )
                )
                character = "bearish"
                bos_low_armed = False

    # Final character from swing labels if no decisive events updated it oddly
    label_character = _character_from_labels(swings)
    if character in {"unknown", "chop"} and label_character in {"bullish", "bearish"}:
        character = label_character

    invalidation: float | None
    if character == "bullish":
        invalidation = last_ll if last_ll is not None else last_hl if last_hl is not None else last_low
    elif character == "bearish":
        invalidation = last_hh if last_hh is not None else last_lh if last_lh is not None else last_high
    else:
        invalidation = None

    if break_mode == "close":
        notes.append("wick_not_enough_for_break")
    notes.append("bos_one_per_swing")

    return StructureSnapshot(
        character=character,
        swings=tuple(swings),
        events=tuple(events),
        last_event=events[-1] if events else None,
        last_swing_high=last_high,
        last_swing_low=last_low,
        invalidation=invalidation,
        pivot_n=pivot_n,
        break_mode=break_mode,
        notes=tuple(dict.fromkeys(notes)),
    )
