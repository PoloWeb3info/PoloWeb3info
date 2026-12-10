"""Classic candlestick pattern detectors — context required before any trade bias.

Hard rule: detecting a pattern is NOT enough to place. Callers must also check
location (zone), relative volume, and higher-timeframe bias.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from ai_futures_pro.analysis.anatomy import CandleAnatomy, measure_bar


@dataclass
class PatternHit:
    name: str
    side: str  # bull / bear / neutral
    strength: float  # 0..1 geometric quality
    bars: int
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _bars(
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float],
) -> list[CandleAnatomy]:
    out = []
    for i in range(len(closes)):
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


def detect_patterns(
    opens: list[float],
    highs: list[float],
    lows: list[float],
    closes: list[float],
    volumes: list[float] | None = None,
) -> list[PatternHit]:
    vols = volumes or [0.0] * len(closes)
    if len(closes) < 3:
        return []
    bars = _bars(opens, highs, lows, closes, vols)
    a = bars[-1]
    b = bars[-2]
    c = bars[-3] if len(bars) >= 3 else None
    hits: list[PatternHit] = []

    # Doji — tiny body
    if a.body_frac <= 0.08:
        hits.append(
            PatternHit("Doji", "neutral", 1.0 - a.body_frac, 1, "open≈close indecision")
        )

    # Marubozu — almost no wicks, strong body
    if a.body_frac >= 0.85 and a.upper_wick_frac <= 0.08 and a.lower_wick_frac <= 0.08:
        hits.append(
            PatternHit(
                "Marubozu",
                a.side if a.side in {"bull", "bear"} else "neutral",
                a.body_frac,
                1,
                "full-body momentum",
            )
        )

    # Hammer — small body near top, long lower wick (bullish rejection)
    if (
        a.lower_wick_frac >= 0.55
        and a.body_frac <= 0.35
        and a.upper_wick_frac <= 0.2
        and a.side in {"bull", "bear", "doji_side"}
    ):
        hits.append(
            PatternHit("Hammer", "bull", a.lower_wick_frac, 1, "lower rejection")
        )

    # Shooting Star — small body near bottom, long upper wick
    if (
        a.upper_wick_frac >= 0.55
        and a.body_frac <= 0.35
        and a.lower_wick_frac <= 0.2
    ):
        hits.append(
            PatternHit("Shooting Star", "bear", a.upper_wick_frac, 1, "upper rejection")
        )

    # Pin Bar — long wick ≥2x body on one side
    if a.lower_wick >= a.body * 2 and a.lower_wick_frac >= 0.5 and a.upper_wick_frac < 0.25:
        hits.append(PatternHit("Pin Bar", "bull", min(1.0, a.lower_wick / max(a.body, 1e-12) / 3), 1, "bull pin"))
    if a.upper_wick >= a.body * 2 and a.upper_wick_frac >= 0.5 and a.lower_wick_frac < 0.25:
        hits.append(PatternHit("Pin Bar", "bear", min(1.0, a.upper_wick / max(a.body, 1e-12) / 3), 1, "bear pin"))

    # Bullish / Bearish Engulfing
    if b.side == "bear" and a.side == "bull" and a.open <= b.close and a.close >= b.open and a.body > b.body:
        hits.append(PatternHit("Bullish Engulfing", "bull", min(1.0, a.body / max(b.body, 1e-12) / 2), 2, "engulfs prior bear"))
    if b.side == "bull" and a.side == "bear" and a.open >= b.close and a.close <= b.open and a.body > b.body:
        hits.append(PatternHit("Bearish Engulfing", "bear", min(1.0, a.body / max(b.body, 1e-12) / 2), 2, "engulfs prior bull"))

    # Inside Bar / Outside Bar
    if a.high <= b.high and a.low >= b.low:
        hits.append(PatternHit("Inside Bar", "neutral", 0.7, 2, "range contraction"))
    if a.high >= b.high and a.low <= b.low and (a.high > b.high or a.low < b.low):
        hits.append(
            PatternHit(
                "Outside Bar",
                a.side if a.side in {"bull", "bear"} else "neutral",
                0.75,
                2,
                "range expansion",
            )
        )

    # Morning Star / Evening Star (3-bar)
    if c is not None:
        # Morning: bear → small → bull close into first body
        if (
            c.side == "bear"
            and b.body_frac <= 0.35
            and a.side == "bull"
            and a.close > (c.open + c.close) / 2
        ):
            hits.append(PatternHit("Morning Star", "bull", 0.8, 3, "3-bar bull reversal"))
        if (
            c.side == "bull"
            and b.body_frac <= 0.35
            and a.side == "bear"
            and a.close < (c.open + c.close) / 2
        ):
            hits.append(PatternHit("Evening Star", "bear", 0.8, 3, "3-bar bear reversal"))

    # De-dupe by name keeping strongest
    best: dict[str, PatternHit] = {}
    for h in hits:
        prev = best.get(h.name)
        if prev is None or h.strength > prev.strength:
            best[h.name] = h
    return list(best.values())


def score_pattern_context(
    patterns: list[PatternHit],
    *,
    zone: str,
    volume: dict[str, Any],
    htf_bias: str | None,
) -> dict[str, Any]:
    """Combine pattern + location + volume + HTF. Never auto-places."""
    if not patterns:
        return {
            "usable": False,
            "bias": "none",
            "score": 0.0,
            "reason": "no_pattern",
            "patterns": [],
            "rule": "pattern_alone_never_places",
        }

    bull = [p for p in patterns if p.side == "bull"]
    bear = [p for p in patterns if p.side == "bear"]
    bias = "none"
    primary = max(patterns, key=lambda p: p.strength)
    if bull and (not bear or max(x.strength for x in bull) > max(x.strength for x in bear)):
        bias = "bull"
        primary = max(bull, key=lambda p: p.strength)
    elif bear:
        bias = "bear"
        primary = max(bear, key=lambda p: p.strength)

    score = primary.strength * 40.0
    reasons: list[str] = [f"pattern={primary.name}"]

    # Location: bullish patterns preferred at demand; bearish at supply
    zone_ok = False
    if bias == "bull" and zone in {"demand", "compressed"}:
        score += 25
        zone_ok = True
        reasons.append(f"zone={zone}_aligned")
    elif bias == "bear" and zone in {"supply", "compressed"}:
        score += 25
        zone_ok = True
        reasons.append(f"zone={zone}_aligned")
    elif zone == "mid_range":
        score -= 10
        reasons.append("zone=mid_range_weak")
    else:
        score -= 15
        reasons.append(f"zone={zone}_against")

    vol_ok = bool(volume.get("elevated") or volume.get("spike"))
    if vol_ok:
        score += 20
        reasons.append(f"rel_volume={volume.get('rel_volume')}")
    elif volume.get("dry"):
        score -= 15
        reasons.append("volume_dry")
    else:
        reasons.append("volume_average")

    htf = (htf_bias or "na").lower()
    htf_ok = False
    if bias == "bull" and htf in {"up", "bull", "bullish"}:
        score += 20
        htf_ok = True
        reasons.append("htf_aligned")
    elif bias == "bear" and htf in {"down", "bear", "bearish"}:
        score += 20
        htf_ok = True
        reasons.append("htf_aligned")
    elif htf in {"na", "range", "unknown", ""}:
        reasons.append("htf_unknown")
    else:
        score -= 20
        reasons.append("htf_against")

    # Momentum-only (Marubozu) at the wrong zone is a chase — not usable.
    primary_name = str(primary.name or "")
    momentum_chase = primary_name in {"Marubozu", "Three Soldiers", "Three Crows"}
    # Usable: pattern + zone aligned (or mid_range with non-chase), volume helps but
    # cannot alone green-light a supply Marubozu / demand bear pattern.
    usable = (
        bias in {"bull", "bear"}
        and score >= 55
        and (
            zone_ok
            or (zone == "mid_range" and vol_ok and not momentum_chase)
        )
        and not (htf in {"up", "bull", "bullish"} and bias == "bear" and not zone_ok)
        and not (htf in {"down", "bear", "bearish"} and bias == "bull" and not zone_ok)
        and not (momentum_chase and not zone_ok)
    )
    if momentum_chase and not zone_ok:
        reasons.append("momentum_chase_zone_against")

    return {
        "usable": usable,
        "bias": bias,
        "score": round(max(0.0, min(100.0, score)), 1),
        "primary": primary.to_dict(),
        "patterns": [p.to_dict() for p in patterns],
        "zone": zone,
        "volume": volume,
        "htf_bias": htf,
        "htf_aligned": htf_ok,
        "zone_aligned": zone_ok,
        "volume_ok": vol_ok,
        "reasons": reasons,
        "rule": "pattern_alone_never_places",
    }
