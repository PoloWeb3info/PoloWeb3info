"""Step 3.2 — Market Structure Analysis.

HH / HL / LH / LL, BOS, CHoCH, continuation, reversal, range, consolidation.

Swing High/Low + ATR filtering so small noise is not treated as a structure break.
Matches published PA concepts (HH→HL→BOS; LH then break of HL = CHoCH).
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ai_futures_pro.analysis.indicators import atr


@dataclass
class Pivot:
    index: int
    price: float
    kind: str  # HH HL LH LL swing_high swing_low

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def swing_pivots(
    highs: list[float],
    lows: list[float],
    left: int = 2,
    right: int = 2,
    *,
    atr_values: list[float | None] | None = None,
    min_atr_mult: float = 0.35,
) -> list[Pivot]:
    """Fractal swings; optional ATR filter drops tiny noise pivots."""
    pivots: list[Pivot] = []
    n = len(highs)
    for i in range(left, n - right):
        window_h = highs[i - left : i + right + 1]
        window_l = lows[i - left : i + right + 1]
        if highs[i] == max(window_h):
            pivots.append(Pivot(i, highs[i], "swing_high"))
        if lows[i] == min(window_l):
            pivots.append(Pivot(i, lows[i], "swing_low"))

    if not atr_values or min_atr_mult <= 0:
        return pivots

    filtered: list[Pivot] = []
    last_high: Pivot | None = None
    last_low: Pivot | None = None
    for p in pivots:
        a = atr_values[p.index] if p.index < len(atr_values) else None
        thresh = (a or 0.0) * min_atr_mult
        if p.kind == "swing_high":
            if last_high is None or abs(p.price - last_high.price) >= thresh or p.price > last_high.price:
                # Keep if first, meaningfully different, or new extreme
                if last_high is None or p.price > last_high.price or abs(p.price - last_high.price) >= thresh:
                    filtered.append(p)
                    last_high = p
        else:
            if last_low is None or abs(p.price - last_low.price) >= thresh or p.price < last_low.price:
                if last_low is None or p.price < last_low.price or abs(p.price - last_low.price) >= thresh:
                    filtered.append(p)
                    last_low = p
    return filtered or pivots


def label_structure(pivots: list[Pivot], *, atr_eps: float = 0.0) -> list[Pivot]:
    """Label swing highs/lows as HH/HL/LH/LL with optional ATR epsilon."""
    highs = [p for p in pivots if p.kind == "swing_high"]
    lows = [p for p in pivots if p.kind == "swing_low"]
    out: list[Pivot] = []
    last_h = None
    for p in highs:
        if last_h is None:
            kind = "HH"
        elif p.price > last_h + atr_eps:
            kind = "HH"
        elif p.price < last_h - atr_eps:
            kind = "LH"
        else:
            kind = "LH"  # equal-ish high → treat as LH (failed HH)
        out.append(Pivot(p.index, p.price, kind))
        last_h = p.price
    last_l = None
    for p in lows:
        if last_l is None:
            kind = "HL"
        elif p.price > last_l + atr_eps:
            kind = "HL"
        elif p.price < last_l - atr_eps:
            kind = "LL"
        else:
            kind = "LL"
        out.append(Pivot(p.index, p.price, kind))
        last_l = p.price
    out.sort(key=lambda x: x.index)
    return out


def _last_of(labeled: list[Pivot], kinds: set[str]) -> Pivot | None:
    for p in reversed(labeled):
        if p.kind in kinds:
            return p
    return None


def _regime_from_labels(labels: list[str]) -> str:
    if len(labels) < 4:
        return "unknown"
    bull = labels.count("HH") + labels.count("HL")
    bear = labels.count("LH") + labels.count("LL")
    # Consolidation: many alternating equals / mixed without clear majority
    recent = labels[-6:]
    unique = set(recent)
    if len(recent) >= 4 and len(unique) >= 3 and abs(bull - bear) <= 1:
        return "consolidation"
    if bull >= bear + 2:
        return "bullish"
    if bear >= bull + 2:
        return "bearish"
    return "range"


def analyze_market_structure(
    highs: list[float],
    lows: list[float],
    closes: list[float],
    *,
    left: int = 2,
    right: int = 2,
    atr_len: int = 14,
    swing_atr_mult: float = 0.35,
    break_atr_mult: float = 0.15,
) -> dict[str, Any]:
    """Full Step 3.2 structure report with ATR-filtered BOS/CHoCH."""
    if len(closes) < max(40, atr_len + left + right + 5):
        return {
            "step": "3.2",
            "status": "insufficient_bars",
            "bias": "unknown",
            "regime": "unknown",
            "event": None,
            "labels": [],
        }

    atr_series = atr(highs, lows, closes, atr_len)
    atr_now = atr_series[-1] or (closes[-1] * 0.01)
    break_buf = atr_now * break_atr_mult
    label_eps = atr_now * 0.05

    raw = swing_pivots(
        highs,
        lows,
        left=left,
        right=right,
        atr_values=atr_series,
        min_atr_mult=swing_atr_mult,
    )
    labeled = label_structure(raw, atr_eps=label_eps)
    labels = [p.kind for p in labeled]
    regime = _regime_from_labels(labels)

    last_hh = _last_of(labeled, {"HH"})
    last_hl = _last_of(labeled, {"HL"})
    last_lh = _last_of(labeled, {"LH"})
    last_ll = _last_of(labeled, {"LL"})

    # Structural reference levels for BOS / CHoCH (Miro logic)
    # Bull BOS: close breaks above prior HH by ATR buffer
    # Bear BOS: close breaks below prior LL by ATR buffer
    # CHoCH down: was bullish (HH/HL), then LH, then break below last HL
    # CHoCH up: was bearish (LL/LH), then HL, then break above last LH
    px = closes[-1]
    event: str | None = None
    event_level: float | None = None
    trend_state = "neutral"

    # Determine prior trend from labeled sequence before last 1–2 pivots
    prior = labels[:-1] if len(labels) > 1 else labels
    prior_regime = _regime_from_labels(prior) if prior else regime

    # CHoCH detection (priority over continuation BOS when character flips)
    if (
        prior_regime == "bullish"
        and last_hl is not None
        and last_lh is not None
        and last_hh is not None
        and last_lh.index > last_hh.index
        and px < last_hl.price - break_buf
    ):
        event = "CHoCH_down"
        event_level = last_hl.price
        trend_state = "reversal_bearish"
        regime = "bearish"
    elif (
        prior_regime == "bearish"
        and last_lh is not None
        and last_hl is not None
        and last_ll is not None
        and last_hl.index > last_ll.index
        and px > last_lh.price + break_buf
    ):
        event = "CHoCH_up"
        event_level = last_lh.price
        trend_state = "reversal_bullish"
        regime = "bullish"
    else:
        # BOS continuation
        # Find the most recent opposite-confirmed structure level
        if last_hh is not None and px > last_hh.price + break_buf:
            # Only bull BOS if not already past a newer HH without pullback noise
            event = "BOS_up"
            event_level = last_hh.price
            trend_state = "continuation_bullish"
            if regime in {"range", "consolidation", "unknown"}:
                regime = "bullish"
        elif last_ll is not None and px < last_ll.price - break_buf:
            event = "BOS_down"
            event_level = last_ll.price
            trend_state = "continuation_bearish"
            if regime in {"range", "consolidation", "unknown"}:
                regime = "bearish"
        elif regime == "bullish":
            trend_state = "continuation_bullish"
        elif regime == "bearish":
            trend_state = "continuation_bearish"
        elif regime == "consolidation":
            trend_state = "consolidation"
        else:
            trend_state = "range"

    # Range vs consolidation refinement via ATR compression + label mix
    recent_ranges = [
        highs[i] - lows[i] for i in range(max(0, len(closes) - 12), len(closes))
    ]
    avg_range = sum(recent_ranges) / max(len(recent_ranges), 1)
    if avg_range < atr_now * 0.85 and regime in {"range", "consolidation", "unknown"}:
        regime = "consolidation"
        if trend_state in {"range", "neutral"}:
            trend_state = "consolidation"
    elif regime == "range" or (
        abs(labels[-6:].count("HH") + labels[-6:].count("HL") - (labels[-6:].count("LH") + labels[-6:].count("LL")))
        <= 1
        and event is None
    ):
        if regime not in {"bullish", "bearish"}:
            regime = "range"
            if trend_state not in {
                "continuation_bullish",
                "continuation_bearish",
                "reversal_bullish",
                "reversal_bearish",
                "consolidation",
            }:
                trend_state = "range"

    bias = {
        "bullish": "bullish",
        "bearish": "bearish",
        "range": "range",
        "consolidation": "range",
        "unknown": "unknown",
    }.get(regime, "unknown")

    return {
        "step": "3.2",
        "engine": "market_structure_v2",
        "status": "ok",
        "bias": bias,
        "regime": regime,  # bullish|bearish|range|consolidation|unknown
        "trend_state": trend_state,
        "event": event,  # BOS_up|BOS_down|CHoCH_up|CHoCH_down|None
        "event_level": event_level,
        "labels": labels[-12:],
        "pivots": [p.to_dict() for p in labeled[-12:]],
        "levels": {
            "last_hh": last_hh.price if last_hh else None,
            "last_hl": last_hl.price if last_hl else None,
            "last_lh": last_lh.price if last_lh else None,
            "last_ll": last_ll.price if last_ll else None,
        },
        "atr": atr_now,
        "filters": {
            "swing_atr_mult": swing_atr_mult,
            "break_atr_mult": break_atr_mult,
            "break_buffer": break_buf,
            "swing_count_raw": len(raw),
            "swing_count_labeled": len(labeled),
        },
        "flags": {
            "hh": last_hh is not None,
            "hl": last_hl is not None,
            "lh": last_lh is not None,
            "ll": last_ll is not None,
            "bos": event in {"BOS_up", "BOS_down"} if event else False,
            "choch": event in {"CHoCH_up", "CHoCH_down"} if event else False,
            "trend_continuation": trend_state.startswith("continuation_"),
            "trend_reversal": trend_state.startswith("reversal_"),
            "range_market": regime == "range",
            "consolidation": regime == "consolidation",
        },
    }


def detect_bos_choch(labeled: list[Pivot]) -> dict:
    """Backward-compatible summary used by older callers."""
    recent = labeled[-6:]
    kinds = [p.kind for p in recent]
    bull = kinds.count("HH") + kinds.count("HL")
    bear = kinds.count("LH") + kinds.count("LL")
    bias = "bullish" if bull > bear else "bearish" if bear > bull else "range"
    event = None
    if len(recent) >= 2:
        # Prefer last pivot character shifts
        highs = [p for p in recent if p.kind in {"HH", "LH"}]
        lows = [p for p in recent if p.kind in {"HL", "LL"}]
        if highs and lows:
            last = recent[-1]
            if last.kind == "HH":
                event = "BOS_up"
            elif last.kind == "LL":
                event = "BOS_down"
            elif last.kind == "LH" and any(x.kind == "HL" for x in recent[:-1]):
                event = "CHoCH_down"
            elif last.kind == "HL" and any(x.kind == "LH" for x in recent[:-1]):
                event = "CHoCH_up"
    return {"bias": bias, "event": event, "labels": kinds, "step": "3.2_compat"}
