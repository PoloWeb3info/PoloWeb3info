"""Step 3.1 — Candle Anatomy Analysis.

Extracts Open/High/Low/Close/Body/Upper Wick/Lower Wick/Range/Volume
and buyer/seller strength metrics. Pattern names alone never place trades.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any


@dataclass
class CandleAnatomy:
    index: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    body: float
    upper_wick: float
    lower_wick: float
    range: float
    body_frac: float
    upper_wick_frac: float
    lower_wick_frac: float
    side: str  # bull / bear / doji_side
    buyer_strength: float  # 0..1 close location in range
    seller_strength: float
    rejection_up: bool
    rejection_down: bool
    indecision: bool
    momentum_body: bool

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def measure_bar(
    o: float,
    h: float,
    l: float,
    c: float,
    v: float,
    *,
    index: int = -1,
) -> CandleAnatomy:
    rng = max(h - l, 1e-12)
    body = abs(c - o)
    upper = h - max(o, c)
    lower = min(o, c) - l
    body_frac = body / rng
    upper_frac = upper / rng
    lower_frac = lower / rng
    if c > o:
        side = "bull"
    elif c < o:
        side = "bear"
    else:
        side = "doji_side"
    # Close location in range = buyer pressure proxy
    buyer = (c - l) / rng
    seller = 1.0 - buyer
    return CandleAnatomy(
        index=index,
        open=o,
        high=h,
        low=l,
        close=c,
        volume=v,
        body=body,
        upper_wick=upper,
        lower_wick=lower,
        range=rng,
        body_frac=round(body_frac, 6),
        upper_wick_frac=round(upper_frac, 6),
        lower_wick_frac=round(lower_frac, 6),
        side=side,
        buyer_strength=round(buyer, 4),
        seller_strength=round(seller, 4),
        rejection_up=upper > body * 1.5 and upper_frac > 0.35,
        rejection_down=lower > body * 1.5 and lower_frac > 0.35,
        indecision=body_frac < 0.12,
        momentum_body=body_frac > 0.55,
    )


def anatomy_series(
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
) -> list[CandleAnatomy]:
    out: list[CandleAnatomy] = []
    n = len(closes)
    for i in range(n):
        out.append(
            measure_bar(
                opens[i],
                highs[i],
                lows[i],
                closes[i],
                volumes[i] if i < len(volumes) else 0.0,
                index=i,
            )
        )
    return out


def volume_context(volumes: list[float], lookback: int = 20) -> dict[str, Any]:
    if not volumes:
        return {"rel_volume": 0.0, "spike": False, "avg": 0.0, "last": 0.0}
    last = volumes[-1]
    window = volumes[-lookback:] if len(volumes) >= lookback else volumes[:-1] or volumes
    avg = sum(window) / max(len(window), 1)
    rel = last / avg if avg else 1.0
    return {
        "last": last,
        "avg": avg,
        "rel_volume": round(rel, 3),
        "spike": rel >= 1.6,
        "elevated": rel >= 1.2,
        "dry": rel <= 0.7,
    }


def location_context(
    anatomy: CandleAnatomy,
    highs: list[float],
    lows: list[float],
    lookback: int = 20,
) -> dict[str, Any]:
    """Where the pattern formed — near swing high/low (supply/demand proxy)."""
    if len(highs) < 5:
        return {"zone": "unknown"}
    window_h = highs[-(lookback + 1) : -1] or highs[:-1]
    window_l = lows[-(lookback + 1) : -1] or lows[:-1]
    if not window_h or not window_l:
        return {"zone": "unknown"}
    swing_high = max(window_h)
    swing_low = min(window_l)
    atr_proxy = max((swing_high - swing_low) / max(lookback, 1), anatomy.range)
    near_supply = anatomy.high >= swing_high - atr_proxy * 0.35
    near_demand = anatomy.low <= swing_low + atr_proxy * 0.35
    if near_supply and not near_demand:
        zone = "supply"
    elif near_demand and not near_supply:
        zone = "demand"
    elif near_supply and near_demand:
        zone = "compressed"
    else:
        zone = "mid_range"
    return {
        "zone": zone,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "near_supply": near_supply,
        "near_demand": near_demand,
    }
