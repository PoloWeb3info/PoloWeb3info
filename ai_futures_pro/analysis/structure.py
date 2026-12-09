"""Market structure helpers — BOS/CHoCH-style pivots (published PA concepts)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Pivot:
    index: int
    price: float
    kind: str  # HH HL LH LL swing_high swing_low


def swing_pivots(
    highs: list[float], lows: list[float], left: int = 2, right: int = 2
) -> list[Pivot]:
    pivots: list[Pivot] = []
    n = len(highs)
    for i in range(left, n - right):
        window_h = highs[i - left : i + right + 1]
        window_l = lows[i - left : i + right + 1]
        if highs[i] == max(window_h):
            pivots.append(Pivot(i, highs[i], "swing_high"))
        if lows[i] == min(window_l):
            pivots.append(Pivot(i, lows[i], "swing_low"))
    return pivots


def label_structure(pivots: list[Pivot]) -> list[Pivot]:
    highs = [p for p in pivots if p.kind == "swing_high"]
    lows = [p for p in pivots if p.kind == "swing_low"]
    out: list[Pivot] = []
    last_h = None
    for p in highs:
        kind = "HH" if last_h is not None and p.price > last_h else "LH"
        if last_h is None:
            kind = "HH"
        out.append(Pivot(p.index, p.price, kind))
        last_h = p.price
    last_l = None
    for p in lows:
        kind = "HL" if last_l is not None and p.price > last_l else "LL"
        if last_l is None:
            kind = "HL"
        out.append(Pivot(p.index, p.price, kind))
        last_l = p.price
    out.sort(key=lambda x: x.index)
    return out


def detect_bos_choch(labeled: list[Pivot]) -> dict:
    """Heuristic: last two highs/lows decide BOS vs CHoCH bias."""
    recent = labeled[-6:]
    kinds = [p.kind for p in recent]
    bull = kinds.count("HH") + kinds.count("HL")
    bear = kinds.count("LH") + kinds.count("LL")
    bias = "bullish" if bull > bear else "bearish" if bear > bull else "range"
    event = None
    if len(recent) >= 2:
        a, b = recent[-2], recent[-1]
        if a.kind in {"LL", "LH"} and b.kind == "HH":
            event = "BOS_up"
        elif a.kind in {"HH", "HL"} and b.kind == "LL":
            event = "BOS_down"
        elif a.kind in {"HH", "HL"} and b.kind == "LH":
            event = "CHoCH_down"
        elif a.kind in {"LL", "LH"} and b.kind == "HL":
            event = "CHoCH_up"
    return {"bias": bias, "event": event, "labels": kinds}
