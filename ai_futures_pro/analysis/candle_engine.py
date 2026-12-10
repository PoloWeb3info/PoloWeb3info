"""Deep candle analysis engine — multi-confirm only; no single-pattern places."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from ai_futures_pro.analysis.indicators import atr, ema, macd, rsi
from ai_futures_pro.analysis.structure import analyze_market_structure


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
    candle_behavior: dict[str, Any] | None = None,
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
    from ai_futures_pro.analysis.anatomy import measure_bar, volume_context

    measured = measure_bar(o, h, l, c, v, index=len(bars["c"]) - 1)
    anatomy = measured.to_dict()
    if candle_behavior and candle_behavior.get("anatomy"):
        anatomy = candle_behavior["anatomy"]

    bullish_candle = c > o
    psychology = {
        "rejection_up": measured.rejection_up,
        "rejection_down": measured.rejection_down,
        "indecision": measured.indecision,
        "momentum": measured.momentum_body,
        "side": measured.side,
        "buyer_strength": measured.buyer_strength,
        "seller_strength": measured.seller_strength,
    }
    if candle_behavior and candle_behavior.get("psychology"):
        psychology = candle_behavior["psychology"]

    volume = volume_context(bars["v"])
    if candle_behavior and candle_behavior.get("volume"):
        volume = candle_behavior["volume"]
    vol_ratio = float(volume.get("rel_volume") or 1.0)

    structure = analyze_market_structure(bars["h"], bars["l"], bars["c"])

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

    # Structure (Step 3.2) — range/consolidation alone is not a directional confirm
    flags = structure.get("flags") or {}
    if structure.get("bias") == "bullish" and (
        flags.get("trend_continuation")
        or structure.get("event") in {"BOS_up", "CHoCH_up"}
        or structure.get("trend_state") == "reversal_bullish"
    ):
        confs.append(
            Confirmation(
                "structure_bull",
                True,
                f"{structure.get('event') or structure.get('trend_state')} {structure.get('regime')}",
            )
        )
    elif structure.get("bias") == "bearish" and (
        flags.get("trend_continuation")
        or structure.get("event") in {"BOS_down", "CHoCH_down"}
        or structure.get("trend_state") == "reversal_bearish"
    ):
        confs.append(
            Confirmation(
                "structure_bear",
                True,
                f"{structure.get('event') or structure.get('trend_state')} {structure.get('regime')}",
            )
        )
    else:
        confs.append(
            Confirmation(
                "structure",
                False,
                f"regime={structure.get('regime')} event={structure.get('event')}",
            )
        )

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
            bool(volume.get("spike") or vol_ratio >= 1.2),
            f"rel={vol_ratio:.2f}",
        )
    )

    # Candle psychology: rejection / demand-side momentum only — not supply Marubozu chase
    near_demand = bool(zones.get("near_demand"))
    near_supply = bool(zones.get("near_supply"))
    if psychology.get("rejection_down") or (
        psychology.get("momentum") and bullish_candle and near_demand and not near_supply
    ):
        confs.append(Confirmation("candle_bull", True, str(psychology)))
    elif psychology.get("rejection_up") or (
        psychology.get("momentum")
        and not bullish_candle
        and near_supply
        and not near_demand
    ):
        confs.append(Confirmation("candle_bear", True, str(psychology)))
    elif psychology.get("momentum") and bullish_candle and near_supply:
        confs.append(
            Confirmation(
                "candle",
                False,
                "momentum_at_supply_chase_not_entry_confirm",
            )
        )
    elif psychology.get("momentum") and (not bullish_candle) and near_demand:
        confs.append(
            Confirmation(
                "candle",
                False,
                "momentum_at_demand_chase_not_entry_confirm",
            )
        )
    else:
        confs.append(Confirmation("candle", False, str(psychology)))

    # Phase 3.1 pattern context — ONE confirm only when zone+volume+HTF scored usable
    pc = (candle_behavior or {}).get("pattern_context") or {}
    if pc.get("usable") and pc.get("bias") == "bull":
        confs.append(
            Confirmation(
                "pattern_bull",
                True,
                f"{(pc.get('primary') or {}).get('name')} zone/vol/htf",
            )
        )
    elif pc.get("usable") and pc.get("bias") == "bear":
        confs.append(
            Confirmation(
                "pattern_bear",
                True,
                f"{(pc.get('primary') or {}).get('name')} zone/vol/htf",
            )
        )
    else:
        confs.append(
            Confirmation(
                "pattern",
                False,
                "pattern_alone_never_places" if not pc.get("usable") else str(pc.get("bias")),
            )
        )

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
            "pattern_bull",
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
            "pattern_bear",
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

    # Hard rule: never place on single RSI / single candle / single pattern alone
    if decision in {"LONG", "SHORT"} and side_bull + side_bear < min_confirmations:
        decision = "WAIT"
        reasons.append("blocked_insufficient_independent_confirms")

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
