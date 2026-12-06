"""PRD §7 — Automatic Market Structure Analysis.

Confirmed pivots only: a swing is marked after `right` candles exist on both sides.
No signal may use a pivot before its confirmation index was knowable (no future leakage).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

PivotKind = Literal["swing_high", "swing_low"]
StructureLabel = Literal["HH", "HL", "LH", "LL"]


@dataclass
class MarketStructureConfig:
    pivot_left: int = 3
    pivot_right: int = 3
    zone_merge_atr_mult: float = 0.35
    zone_padding_atr_mult: float = 0.15
    breakout_buffer_atr_mult: float = 0.05
    retest_lookback: int = 12
    fake_breakout_max_bars: int = 4
    max_zones: int = 8
    atr_period: int = 14

    def normalized(self) -> "MarketStructureConfig":
        return MarketStructureConfig(
            pivot_left=max(1, int(self.pivot_left)),
            pivot_right=max(1, int(self.pivot_right)),
            zone_merge_atr_mult=max(0.05, float(self.zone_merge_atr_mult)),
            zone_padding_atr_mult=max(0.0, float(self.zone_padding_atr_mult)),
            breakout_buffer_atr_mult=max(0.0, float(self.breakout_buffer_atr_mult)),
            retest_lookback=max(2, int(self.retest_lookback)),
            fake_breakout_max_bars=max(1, int(self.fake_breakout_max_bars)),
            max_zones=max(2, int(self.max_zones)),
            atr_period=max(2, int(self.atr_period)),
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "pivot_left": c.pivot_left,
            "pivot_right": c.pivot_right,
            "zone_merge_atr_mult": c.zone_merge_atr_mult,
            "zone_padding_atr_mult": c.zone_padding_atr_mult,
            "breakout_buffer_atr_mult": c.breakout_buffer_atr_mult,
            "retest_lookback": c.retest_lookback,
            "fake_breakout_max_bars": c.fake_breakout_max_bars,
            "max_zones": c.max_zones,
            "atr_period": c.atr_period,
            "confirmed_pivots_only": True,
            "no_future_leakage": True,
        }


@dataclass
class Pivot:
    index: int
    confirm_index: int
    kind: PivotKind
    price: float
    time: int
    label: StructureLabel | None = None


def _ts_sec(candle: dict[str, float]) -> int:
    ts = float(candle.get("ts") or 0)
    return int(ts // 1000) if ts > 1e12 else int(ts)


def _atr(candles: list[dict[str, float]], period: int) -> float:
    if len(candles) < period + 1:
        return abs(float(candles[-1]["high"]) - float(candles[-1]["low"])) if candles else 0.0
    trs: list[float] = []
    for i in range(1, len(candles)):
        h = float(candles[i]["high"])
        l = float(candles[i]["low"])
        pc = float(candles[i - 1]["close"])
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    window = trs[-period:]
    return sum(window) / len(window) if window else 0.0


def find_confirmed_pivots(
    candles: list[dict[str, float]],
    *,
    left: int = 3,
    right: int = 3,
    as_of_index: int | None = None,
) -> list[Pivot]:
    """Return pivots whose confirmation index <= as_of_index (default: last bar).

    Pivot at i is confirmed only when bars i-left..i+right exist and the extreme
    holds. Confirmation time is candle index i+right — never earlier.
    """
    n = len(candles)
    if n < left + right + 1:
        return []
    end = n - 1 if as_of_index is None else min(as_of_index, n - 1)
    pivots: list[Pivot] = []
    # Last index that can be a pivot candidate with full right-side confirmation
    last_candidate = end - right
    for i in range(left, last_candidate + 1):
        confirm_i = i + right
        if confirm_i > end:
            continue
        hi = float(candles[i]["high"])
        lo = float(candles[i]["low"])
        left_highs = [float(candles[j]["high"]) for j in range(i - left, i)]
        right_highs = [float(candles[j]["high"]) for j in range(i + 1, i + right + 1)]
        left_lows = [float(candles[j]["low"]) for j in range(i - left, i)]
        right_lows = [float(candles[j]["low"]) for j in range(i + 1, i + right + 1)]
        is_sh = hi > max(left_highs) and hi > max(right_highs)
        is_sl = lo < min(left_lows) and lo < min(right_lows)
        if is_sh and not is_sl:
            pivots.append(
                Pivot(
                    index=i,
                    confirm_index=confirm_i,
                    kind="swing_high",
                    price=hi,
                    time=_ts_sec(candles[i]),
                )
            )
        elif is_sl and not is_sh:
            pivots.append(
                Pivot(
                    index=i,
                    confirm_index=confirm_i,
                    kind="swing_low",
                    price=lo,
                    time=_ts_sec(candles[i]),
                )
            )
    return pivots


def label_structure(pivots: list[Pivot]) -> list[Pivot]:
    """Assign HH/HL/LH/LL using only previously confirmed pivots of the same kind."""
    last_high: Pivot | None = None
    last_low: Pivot | None = None
    out: list[Pivot] = []
    for p in pivots:
        labeled = Pivot(
            index=p.index,
            confirm_index=p.confirm_index,
            kind=p.kind,
            price=p.price,
            time=p.time,
            label=None,
        )
        if p.kind == "swing_high":
            if last_high is None:
                labeled.label = None
            elif p.price > last_high.price:
                labeled.label = "HH"
            else:
                labeled.label = "LH"
            last_high = labeled
        else:
            if last_low is None:
                labeled.label = None
            elif p.price > last_low.price:
                labeled.label = "HL"
            else:
                labeled.label = "LL"
            last_low = labeled
        out.append(labeled)
    return out


def _trend_from_labels(pivots: list[Pivot]) -> str:
    highs = [p for p in pivots if p.kind == "swing_high" and p.label]
    lows = [p for p in pivots if p.kind == "swing_low" and p.label]
    if len(highs) >= 1 and len(lows) >= 1:
        h, l = highs[-1].label, lows[-1].label
        if h == "HH" and l == "HL":
            return "uptrend"
        if h == "LH" and l == "LL":
            return "downtrend"
    if len(highs) >= 2 and highs[-1].label == "HH" and highs[-2].label == "HH":
        return "uptrend"
    if len(lows) >= 2 and lows[-1].label == "LL" and lows[-2].label == "LL":
        return "downtrend"
    return "range"


def detect_bos_choch(
    candles: list[dict[str, float]],
    pivots: list[Pivot],
    *,
    atr: float,
    buffer_mult: float = 0.05,
) -> list[dict[str, Any]]:
    """Detect Break of Structure and Change of Character on confirmed closes only."""
    if len(candles) < 5 or len(pivots) < 2:
        return []
    events: list[dict[str, Any]] = []
    buf = atr * buffer_mult
    # Walk forward bar-by-bar using only pivots confirmed by that bar
    for t in range(1, len(candles)):
        known = [p for p in pivots if p.confirm_index <= t]
        if len(known) < 2:
            continue
        trend = _trend_from_labels(known)
        close = float(candles[t]["close"])
        prev_close = float(candles[t - 1]["close"])
        last_high = next((p for p in reversed(known) if p.kind == "swing_high"), None)
        last_low = next((p for p in reversed(known) if p.kind == "swing_low"), None)
        if last_high is None or last_low is None:
            continue
        # Bullish break of last swing high
        if prev_close <= last_high.price + buf and close > last_high.price + buf:
            kind = "CHoCH" if trend == "downtrend" else "BOS"
            events.append(
                {
                    "type": kind,
                    "direction": "bullish",
                    "price": last_high.price,
                    "index": t,
                    "time": _ts_sec(candles[t]),
                    "pivot_index": last_high.index,
                    "pivot_confirm_index": last_high.confirm_index,
                    "prev_trend": trend,
                    "code": f"{kind.lower()}_bullish",
                }
            )
        # Bearish break of last swing low
        if prev_close >= last_low.price - buf and close < last_low.price - buf:
            kind = "CHoCH" if trend == "uptrend" else "BOS"
            events.append(
                {
                    "type": kind,
                    "direction": "bearish",
                    "price": last_low.price,
                    "index": t,
                    "time": _ts_sec(candles[t]),
                    "pivot_index": last_low.index,
                    "pivot_confirm_index": last_low.confirm_index,
                    "prev_trend": trend,
                    "code": f"{kind.lower()}_bearish",
                }
            )
    # Keep unique by (type, direction, pivot_index) last occurrence
    dedup: dict[tuple[Any, ...], dict[str, Any]] = {}
    for e in events:
        key = (e["type"], e["direction"], e["pivot_index"])
        dedup[key] = e
    return sorted(dedup.values(), key=lambda x: x["index"])


def build_zones(
    pivots: list[Pivot],
    *,
    atr: float,
    merge_mult: float,
    pad_mult: float,
    max_zones: int,
) -> dict[str, list[dict[str, Any]]]:
    merge = atr * merge_mult
    pad = atr * pad_mult
    supports: list[dict[str, Any]] = []
    resistances: list[dict[str, Any]] = []

    def _merge(zones: list[dict[str, Any]], price: float, pivot: Pivot, side: str) -> None:
        for z in zones:
            if abs(z["mid"] - price) <= merge:
                z["prices"].append(price)
                z["mid"] = sum(z["prices"]) / len(z["prices"])
                z["low"] = min(z["prices"]) - pad
                z["high"] = max(z["prices"]) + pad
                z["touches"] = len(z["prices"])
                z["pivots"].append({"index": pivot.index, "confirm_index": pivot.confirm_index, "time": pivot.time})
                return
        zones.append(
            {
                "side": side,
                "mid": price,
                "low": price - pad,
                "high": price + pad,
                "prices": [price],
                "touches": 1,
                "pivots": [{"index": pivot.index, "confirm_index": pivot.confirm_index, "time": pivot.time}],
            }
        )

    for p in pivots:
        if p.kind == "swing_low":
            _merge(supports, p.price, p, "support")
        else:
            _merge(resistances, p.price, p, "resistance")

    supports = sorted(supports, key=lambda z: z["touches"], reverse=True)[:max_zones]
    resistances = sorted(resistances, key=lambda z: z["touches"], reverse=True)[:max_zones]
    return {"support_zones": supports, "resistance_zones": resistances}


def detect_breakout_retest_fake(
    candles: list[dict[str, float]],
    zones: dict[str, list[dict[str, Any]]],
    *,
    atr: float,
    buffer_mult: float,
    retest_lookback: int,
    fake_max_bars: int,
) -> dict[str, Any]:
    if not candles:
        return {"breakouts": [], "retests": [], "fake_breakouts": [], "active": None}
    buf = atr * buffer_mult
    i = len(candles) - 1
    close = float(candles[i]["close"])
    high = float(candles[i]["high"])
    low = float(candles[i]["low"])
    breakouts: list[dict[str, Any]] = []
    retests: list[dict[str, Any]] = []
    fakes: list[dict[str, Any]] = []

    for z in zones.get("resistance_zones") or []:
        top = float(z["high"])
        mid = float(z["mid"])
        # Breakout up: close above zone
        if close > top + buf:
            breakouts.append(
                {
                    "side": "resistance",
                    "direction": "up",
                    "kind": "breakout",
                    "zone_mid": mid,
                    "price": close,
                    "index": i,
                    "time": _ts_sec(candles[i]),
                    "code": "breakout_resistance",
                }
            )
        # Fake: wick above but close back inside
        elif high > top + buf and close < mid:
            # Confirm recent closes were below/inside
            recent = candles[max(0, i - fake_max_bars) : i]
            if recent and all(float(c["close"]) <= top + buf for c in recent):
                fakes.append(
                    {
                        "side": "resistance",
                        "direction": "up",
                        "kind": "fake_breakout",
                        "zone_mid": mid,
                        "price": close,
                        "index": i,
                        "time": _ts_sec(candles[i]),
                        "code": "fake_breakout_resistance",
                    }
                )
        # Retest: previously broke, now back near zone from above
        else:
            look = candles[max(0, i - retest_lookback) : i]
            had_break = any(float(c["close"]) > top + buf for c in look)
            if had_break and low <= top + buf and close >= mid - buf:
                retests.append(
                    {
                        "side": "resistance",
                        "direction": "up",
                        "kind": "retest",
                        "zone_mid": mid,
                        "price": close,
                        "index": i,
                        "time": _ts_sec(candles[i]),
                        "code": "retest_resistance_as_support",
                    }
                )

    for z in zones.get("support_zones") or []:
        bot = float(z["low"])
        mid = float(z["mid"])
        if close < bot - buf:
            breakouts.append(
                {
                    "side": "support",
                    "direction": "down",
                    "kind": "breakout",
                    "zone_mid": mid,
                    "price": close,
                    "index": i,
                    "time": _ts_sec(candles[i]),
                    "code": "breakout_support",
                }
            )
        elif low < bot - buf and close > mid:
            recent = candles[max(0, i - fake_max_bars) : i]
            if recent and all(float(c["close"]) >= bot - buf for c in recent):
                fakes.append(
                    {
                        "side": "support",
                        "direction": "down",
                        "kind": "fake_breakout",
                        "zone_mid": mid,
                        "price": close,
                        "index": i,
                        "time": _ts_sec(candles[i]),
                        "code": "fake_breakout_support",
                    }
                )
        else:
            look = candles[max(0, i - retest_lookback) : i]
            had_break = any(float(c["close"]) < bot - buf for c in look)
            if had_break and high >= bot - buf and close <= mid + buf:
                retests.append(
                    {
                        "side": "support",
                        "direction": "down",
                        "kind": "retest",
                        "zone_mid": mid,
                        "price": close,
                        "index": i,
                        "time": _ts_sec(candles[i]),
                        "code": "retest_support_as_resistance",
                    }
                )

    active = None
    for seq in (fakes, retests, breakouts):
        if seq:
            active = seq[-1]
            break
    return {"breakouts": breakouts, "retests": retests, "fake_breakouts": fakes, "active": active}


def analyze_market_structure(
    candles: list[dict[str, float]],
    cfg: MarketStructureConfig | None = None,
) -> dict[str, Any]:
    """Full §7 analysis on closed candles only (caller responsibility)."""
    cfg = (cfg or MarketStructureConfig()).normalized()
    if len(candles) < cfg.pivot_left + cfg.pivot_right + 5:
        return {
            "ready": False,
            "reason": "insufficient_candles",
            "section": "7_automatic_market_structure_analysis",
            "config": cfg.as_dict(),
        }

    atr = _atr(candles, cfg.atr_period)
    raw_pivots = find_confirmed_pivots(
        candles, left=cfg.pivot_left, right=cfg.pivot_right, as_of_index=len(candles) - 1
    )
    pivots = label_structure(raw_pivots)
    trend = _trend_from_labels(pivots)
    events = detect_bos_choch(
        candles, pivots, atr=atr, buffer_mult=cfg.breakout_buffer_atr_mult
    )
    zones = build_zones(
        pivots,
        atr=atr,
        merge_mult=cfg.zone_merge_atr_mult,
        pad_mult=cfg.zone_padding_atr_mult,
        max_zones=cfg.max_zones,
    )
    br = detect_breakout_retest_fake(
        candles,
        zones,
        atr=atr,
        buffer_mult=cfg.breakout_buffer_atr_mult,
        retest_lookback=cfg.retest_lookback,
        fake_max_bars=cfg.fake_breakout_max_bars,
    )

    swing_highs = [p for p in pivots if p.kind == "swing_high"]
    swing_lows = [p for p in pivots if p.kind == "swing_low"]

    def _pivot_dict(p: Pivot) -> dict[str, Any]:
        return {
            "index": p.index,
            "confirm_index": p.confirm_index,
            "kind": p.kind,
            "price": p.price,
            "time": p.time,
            "label": p.label,
            "confirmed": True,
            "knowable_at_index": p.confirm_index,
        }

    bos = [e for e in events if e["type"] == "BOS"]
    choch = [e for e in events if e["type"] == "CHoCH"]

    # Chart drawing payload: zone bands + pivot markers
    zone_drawings: list[dict[str, Any]] = []
    for z in zones["support_zones"]:
        zone_drawings.append(
            {
                "type": "support_zone",
                "price": z["mid"],
                "low": z["low"],
                "high": z["high"],
                "color": "#2f9e7b",
                "title": f"S×{z['touches']}",
            }
        )
    for z in zones["resistance_zones"]:
        zone_drawings.append(
            {
                "type": "resistance_zone",
                "price": z["mid"],
                "low": z["low"],
                "high": z["high"],
                "color": "#d64545",
                "title": f"R×{z['touches']}",
            }
        )

    markers: list[dict[str, Any]] = []
    for p in pivots[-40:]:
        if p.kind == "swing_high":
            markers.append(
                {
                    "time": p.time,
                    "position": "aboveBar",
                    "color": "#d64545",
                    "shape": "arrowDown",
                    "text": p.label or "SH",
                }
            )
        else:
            markers.append(
                {
                    "time": p.time,
                    "position": "belowBar",
                    "color": "#2f9e7b",
                    "shape": "arrowUp",
                    "text": p.label or "SL",
                }
            )
    for e in events[-20:]:
        markers.append(
            {
                "time": e["time"],
                "position": "aboveBar" if e["direction"] == "bearish" else "belowBar",
                "color": "#c9a227",
                "shape": "circle",
                "text": e["type"],
            }
        )

    return {
        "ready": True,
        "section": "7_automatic_market_structure_analysis",
        "sections": ["7_automatic_market_structure_analysis"],
        "config": cfg.as_dict(),
        "atr": atr,
        "trend": trend,
        "swing_high": [_pivot_dict(p) for p in swing_highs],
        "swing_low": [_pivot_dict(p) for p in swing_lows],
        "pivots": [_pivot_dict(p) for p in pivots],
        "hh": [ _pivot_dict(p) for p in pivots if p.label == "HH"],
        "hl": [ _pivot_dict(p) for p in pivots if p.label == "HL"],
        "lh": [ _pivot_dict(p) for p in pivots if p.label == "LH"],
        "ll": [ _pivot_dict(p) for p in pivots if p.label == "LL"],
        "bos": bos,
        "choch": choch,
        "structure_events": events,
        "support_zones": zones["support_zones"],
        "resistance_zones": zones["resistance_zones"],
        "breakouts": br["breakouts"],
        "retests": br["retests"],
        "fake_breakouts": br["fake_breakouts"],
        "active_event": br["active"] or (events[-1] if events else None),
        "drawings": {
            "zones": zone_drawings,
            "markers": markers,
            "supports": [z["mid"] for z in zones["support_zones"]],
            "resistances": [z["mid"] for z in zones["resistance_zones"]],
        },
        "rules": {
            "confirmed_pivots_only": True,
            "pivot_requires_left_right_candles": True,
            "no_signal_before_pivot_knowable": True,
            "no_future_leakage": True,
        },
        "features": [
            "swing_high",
            "swing_low",
            "higher_high",
            "higher_low",
            "lower_high",
            "lower_low",
            "break_of_structure",
            "change_of_character",
            "support_zones",
            "resistance_zones",
            "breakout",
            "retest",
            "fake_breakout",
            "auto_draw_sr_zones",
            "confirmed_pivots_only",
        ],
        "note": (
            "Pivots confirm only after left+right candles exist. "
            "BOS/CHoCH and zone signals never use unconfirmed pivots."
        ),
    }
