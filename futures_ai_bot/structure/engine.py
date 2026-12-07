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
    SwingPoint,
)


def candles_from_rows(rows: Iterable[dict[str, Any]]) -> list[Candle]:
    return [Candle.from_dict(r) for r in rows]


def _broke_above(candle: Candle, level: float, mode: BreakMode) -> bool:
    if mode == "wick":
        return candle.high > level
    return candle.close > level


def _broke_below(candle: Candle, level: float, mode: BreakMode) -> bool:
    if mode == "wick":
        return candle.low < level
    return candle.close < level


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


def analyze_structure(
    candles: list[Candle] | list[dict[str, Any]],
    *,
    pivot_n: int = 3,
    break_mode: BreakMode = "close",
) -> StructureSnapshot:
    """Analyze HH/HL/LH/LL character and emit BOS/CHoCH events.

    Breaks default to **close** acceptance. Wick-through alone does not count
    unless ``break_mode="wick"``.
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
    last_hl: float | None = None  # last higher-low price (bull invalidation)
    last_lh: float | None = None  # last lower-high price (bear invalidation)
    swing_i = 0

    start = swings[0].index
    for i in range(start, len(bars)):
        # Apply newly confirmed swings whose confirmation bar is <= i.
        # A pivot at index p confirms at bar p+n.
        while swing_i < len(swings) and (swings[swing_i].index + pivot_n) <= i:
            s = swings[swing_i]
            if s.kind == "high":
                last_high = s.price
                if s.label == "LH":
                    last_lh = s.price
                # First high or HH also refreshes active high
            else:
                last_low = s.price
                if s.label == "HL":
                    last_hl = s.price
            character = _character_from_labels(swings[: swing_i + 1])
            swing_i += 1

        c = bars[i]
        # Need both sides to define structure events.
        if last_high is None or last_low is None:
            continue

        if character == "bullish":
            if _broke_above(c, last_high, break_mode):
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
                    )
                )
                # After bullish BOS, wait for a new high pivot before repeating.
                last_high = c.high if break_mode == "wick" else c.close
            inv = last_hl if last_hl is not None else last_low
            if inv is not None and _broke_below(c, inv, break_mode):
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bearish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(inv),
                        break_mode=break_mode,
                        note="close_below_hl" if break_mode == "close" else "wick_below_hl",
                    )
                )
                character = "bearish"
                last_lh = last_high
        elif character == "bearish":
            if _broke_below(c, last_low, break_mode):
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
                    )
                )
                last_low = c.low if break_mode == "wick" else c.close
            inv = last_lh if last_lh is not None else last_high
            if inv is not None and _broke_above(c, inv, break_mode):
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bullish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(inv),
                        break_mode=break_mode,
                        note="close_above_lh" if break_mode == "close" else "wick_above_lh",
                    )
                )
                character = "bullish"
                last_hl = last_low
        else:
            # Chop / unknown: allow first decisive close break to seed character via CHoCH-like note
            if _broke_above(c, last_high, break_mode) and _broke_below(c, last_low, break_mode):
                notes.append(f"ambiguous_break_at_{i}")
            elif _broke_above(c, last_high, break_mode):
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bullish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(last_high),
                        break_mode=break_mode,
                        note="break_up_from_unclear",
                    )
                )
                character = "bullish"
            elif _broke_below(c, last_low, break_mode):
                events.append(
                    StructureEvent(
                        event_type="CHoCH",
                        direction="bearish",
                        index=i,
                        open_time=int(c.open_time),
                        level=float(last_low),
                        break_mode=break_mode,
                        note="break_down_from_unclear",
                    )
                )
                character = "bearish"

    # Final character from swing labels if no decisive events updated it oddly
    label_character = _character_from_labels(swings)
    if character in {"unknown", "chop"} and label_character in {"bullish", "bearish"}:
        character = label_character

    invalidation: float | None
    if character == "bullish":
        invalidation = last_hl if last_hl is not None else last_low
    elif character == "bearish":
        invalidation = last_lh if last_lh is not None else last_high
    else:
        invalidation = None

    if break_mode == "close":
        notes.append("wick_not_enough_for_break")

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
