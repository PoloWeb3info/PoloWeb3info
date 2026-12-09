"""Deep candle analysis engine — multi-confirm only; no single-pattern places."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from ai_futures_pro.analysis.indicators import atr, ema, macd, rsi
from ai_futures_pro.analysis.structure import detect_bos_choch, label_structure, swing_pivots


@dataclass
class Confirmation:
    name: str
    ok: bool
    detail: str


@dataclass
class CandleReport:
    symbol: str
    timeframe: str
    last_close: float
    decision: str  # LONG / SHORT / WAIT
    score: float
    confirmations: list[Confirmation] = field(default_factory=list)
    anatomy: dict[str, Any] = field(default_factory=dict)
    psychology: dict[str, Any] = field(default_factory=dict)
    volume: dict[str, Any] = field(default_factory=dict)
    structure: dict[str, Any] = field(default_factory=dict)
    momentum: dict[str, Any] = field(default_factory=dict)
    volatility: dict[str, Any] = field(default_factory=dict)
    zones: dict[str, Any] = field(default_factory=dict)
    futures_intel: dict[str, Any] = field(default_factory=dict)
    reasons: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


def _parse_klines(raw: list[list[Any]]) -> dict[str, list[float]]:
    o, h, l, c, v = [], [], [], [], []
    for row in raw:
        o.append(float(row[1]))
        h.append(float(row[2]))
        l.append(float(row[3]))
        c.append(float(row[4]))
        v.append(float(row[5]))
    return {"o": o, "h": h, "l": l, "c": c, "v": v}


def analyze_symbol(
    symbol: str,
    klines: list[list[Any]],
    *,
    timeframe: str = "15m",
    min_confirmations: int = 3,
    futures_intel: dict[str, Any] | None = None,
) -> CandleReport:
    bars = _parse_klines(klines)
    if len(bars["c"]) < 40:
        return CandleReport(
            symbol=symbol,
            timeframe=timeframe,
            last_close=bars["c"][-1] if bars["c"] else 0.0,
            decision="WAIT",
            score=0.0,
            reasons=["insufficient_bars"],
        )

    i = -1
    o, h, l, c, v = bars["o"][i], bars["h"][i], bars["l"][i], bars["c"][i], bars["v"][i]
    body = abs(c - o)
    full = max(h - l, 1e-12)
    upper = h - max(o, c)
    lower = min(o, c) - l
    anatomy = {
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "body": body,
        "upper_wick": upper,
        "lower_wick": lower,
        "body_frac": body / full,
    }

    bullish_candle = c > o
    psychology = {
        "rejection_up": upper > body * 1.5 and upper / full > 0.4,
        "rejection_down": lower > body * 1.5 and lower / full > 0.4,
        "indecision": body / full < 0.2,
        "momentum": body / full > 0.55,
        "side": "bull" if bullish_candle else "bear",
    }

    avg_vol = sum(bars["v"][-20:]) / 20
    vol_ratio = v / avg_vol if avg_vol else 1.0
    volume = {"rel_volume": vol_ratio, "spike": vol_ratio >= 1.6}

    piv = swing_pivots(bars["h"], bars["l"])
    labeled = label_structure(piv)
    structure = detect_bos_choch(labeled)

    e20 = ema(bars["c"], 20)
    e50 = ema(bars["c"], 50)
    r = rsi(bars["c"], 14)
    macd_line, macd_sig, macd_hist = macd(bars["c"])
    a = atr(bars["h"], bars["l"], bars["c"], 14)
    momentum = {
        "ema20": e20[-1],
        "ema50": e50[-1],
        "rsi": r[-1],
        "macd_hist": macd_hist[-1],
        "trend": (
            "up"
            if e20[-1] is not None and e50[-1] is not None and e20[-1] > e50[-1]
            else "down"
            if e20[-1] is not None and e50[-1] is not None
            else "na"
        ),
    }
    atr_now = a[-1] or 0.0
    atr_prev = a[-5] if len(a) >= 5 and a[-5] is not None else atr_now
    volatility = {
        "atr": atr_now,
        "regime": "expansion" if atr_now > (atr_prev or 0) * 1.15 else "compression",
    }

    # Simple zone: last swing as S/D proxy + FVG hint
    last_high = max(bars["h"][-10:])
    last_low = min(bars["l"][-10:])
    zones = {
        "supply": last_high,
        "demand": last_low,
        "near_demand": c <= last_low + (atr_now or 0) * 0.4,
        "near_supply": c >= last_high - (atr_now or 0) * 0.4,
        "fvg_up": bars["l"][-1] > bars["h"][-3] if len(bars["h"]) >= 3 else False,
        "fvg_down": bars["h"][-1] < bars["l"][-3] if len(bars["l"]) >= 3 else False,
    }

    intel = futures_intel or {
        "status": "stub",
        "note": "CoinGlass live fields wire in when COINGLASS_API_KEY set",
        "oi": None,
        "funding": None,
        "liquidations": None,
    }

    confs: list[Confirmation] = []

    # Structure
    if structure.get("bias") == "bullish" and structure.get("event") in {
        "BOS_up",
        "CHoCH_up",
        None,
    }:
        confs.append(Confirmation("structure_bull", True, str(structure)))
    elif structure.get("bias") == "bearish" and structure.get("event") in {
        "BOS_down",
        "CHoCH_down",
        None,
    }:
        confs.append(Confirmation("structure_bear", True, str(structure)))
    else:
        confs.append(Confirmation("structure", False, str(structure)))

    # Momentum trend
    if momentum["trend"] == "up" and (r[-1] or 50) > 45:
        confs.append(Confirmation("momentum_bull", True, f"rsi={r[-1]} ema_up"))
    elif momentum["trend"] == "down" and (r[-1] or 50) < 55:
        confs.append(Confirmation("momentum_bear", True, f"rsi={r[-1]} ema_down"))
    else:
        confs.append(Confirmation("momentum", False, f"trend={momentum['trend']}"))

    # Volume
    confs.append(
        Confirmation(
            "volume",
            bool(volume["spike"] or vol_ratio >= 1.2),
            f"rel={vol_ratio:.2f}",
        )
    )

    # Candle psychology aligned
    if psychology["rejection_down"] or (psychology["momentum"] and bullish_candle):
        confs.append(Confirmation("candle_bull", True, str(psychology)))
    elif psychology["rejection_up"] or (psychology["momentum"] and not bullish_candle):
        confs.append(Confirmation("candle_bear", True, str(psychology)))
    else:
        confs.append(Confirmation("candle", False, str(psychology)))

    # Zone
    if zones["near_demand"] and bullish_candle:
        confs.append(Confirmation("zone_demand", True, "near demand"))
    elif zones["near_supply"] and not bullish_candle:
        confs.append(Confirmation("zone_supply", True, "near supply"))
    else:
        confs.append(Confirmation("zone", False, "mid-range"))

    # MACD hist
    mh = macd_hist[-1]
    if mh is not None and mh > 0 and bullish_candle:
        confs.append(Confirmation("macd_bull", True, f"hist={mh:.6f}"))
    elif mh is not None and mh < 0 and not bullish_candle:
        confs.append(Confirmation("macd_bear", True, f"hist={mh:.6f}"))
    else:
        confs.append(Confirmation("macd", False, f"hist={mh}"))

    bull_ok = [c for c in confs if c.ok and ("bull" in c.name or c.name in {"volume", "zone_demand"})]
    bear_ok = [c for c in confs if c.ok and ("bear" in c.name or c.name in {"volume", "zone_supply"})]
    # Count independent ok confirms favoring a side
    bull_names = {c.name for c in confs if c.ok and "bear" not in c.name}
    bear_names = {c.name for c in confs if c.ok and "bull" not in c.name}

    # Re-score with side-aware confirms
    side_bull = sum(
        1
        for c in confs
        if c.ok
        and c.name
        in {
            "structure_bull",
            "momentum_bull",
            "candle_bull",
            "zone_demand",
            "macd_bull",
            "volume",
        }
    )
    side_bear = sum(
        1
        for c in confs
        if c.ok
        and c.name
        in {
            "structure_bear",
            "momentum_bear",
            "candle_bear",
            "zone_supply",
            "macd_bear",
            "volume",
        }
    )

    decision = "WAIT"
    score = 50.0
    reasons: list[str] = []
    if side_bull >= min_confirmations and side_bull > side_bear:
        decision = "LONG"
        score = min(99.0, 55 + side_bull * 8)
        reasons.append(f"multi_confirm_long={side_bull}")
    elif side_bear >= min_confirmations and side_bear > side_bull:
        decision = "SHORT"
        score = min(99.0, 55 + side_bear * 8)
        reasons.append(f"multi_confirm_short={side_bear}")
    else:
        reasons.append(
            f"need>={min_confirmations}_independent confirms (bull={side_bull} bear={side_bear})"
        )

    # Hard rule: never place on single RSI / single candle alone — already enforced by min_confirmations

    return CandleReport(
        symbol=symbol,
        timeframe=timeframe,
        last_close=c,
        decision=decision,
        score=round(score, 1),
        confirmations=confs,
        anatomy=anatomy,
        psychology=psychology,
        volume=volume,
        structure=structure,
        momentum=momentum,
        volatility=volatility,
        zones=zones,
        futures_intel=intel,
        reasons=reasons,
    )
