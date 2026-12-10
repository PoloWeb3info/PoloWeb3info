"""Step 4.3 — Liquidation Heatmap (estimated / modelled zones).

Identifies likely upside/downside liquidation liquidity magnets, assesses
sweep likelihood and post-sweep reversal confirmation.

IMPORTANT: CoinGlass (and local leverage-proxy) heatmaps are often Estimated
or Modelled. They must NOT be treated as the exchange's complete real
liquidation order book.
"""

from __future__ import annotations

from typing import Any


DISCLAIMER = (
    "CoinGlass-এর Liquidation Heatmap অনেক ক্ষেত্রে Estimated বা Modelled Data "
    "হতে পারে। একে Exchange-এর সম্পূর্ণ বাস্তব Liquidation Order Book ধরে নেওয়া যাবে না. "
    "/ Heatmap zones are estimated or modelled — not a full real exchange liquidation book."
)

# Common retail leverage notionals for modelled cluster proxies
_LEVS = (5, 10, 20, 25, 50, 100)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _lev_liq_levels(price: float) -> list[dict[str, Any]]:
    """Approximate liquidation distances from mid for long/short at leverage L.

    Long liq ≈ price * (1 - 1/L); short liq ≈ price * (1 + 1/L)
    (maintenance margin ignored — modelled proxy only).
    """
    out: list[dict[str, Any]] = []
    if price <= 0:
        return out
    for lev in _LEVS:
        dist = 1.0 / lev
        out.append(
            {
                "side": "down",  # long liquidations below
                "price": round(price * (1.0 - dist), 8),
                "leverage": lev,
                "kind": "modelled_long_liq",
                "source": "leverage_proxy",
                "estimated": True,
            }
        )
        out.append(
            {
                "side": "up",  # short liquidations above
                "price": round(price * (1.0 + dist), 8),
                "leverage": lev,
                "kind": "modelled_short_liq",
                "source": "leverage_proxy",
                "estimated": True,
            }
        )
    return out


def _cluster_weight(level: float, price: float, atr: float, anchors: list[float]) -> float:
    """Higher when near ATR-scale and coinciding with structural anchors."""
    if price <= 0 or atr <= 0:
        return 0.0
    dist_atr = abs(level - price) / atr
    # Prefer magnets within ~0.5–4 ATR
    if dist_atr < 0.15:
        prox = 0.4
    elif dist_atr <= 4.0:
        prox = 1.0 - (dist_atr / 5.0)
    else:
        prox = max(0.05, 0.35 - dist_atr * 0.05)
    anchor_boost = 0.0
    for a in anchors:
        if abs(a - level) <= atr * 0.35:
            anchor_boost = max(anchor_boost, 0.45)
    return round(min(1.0, prox + anchor_boost), 4)


def build_liquidation_heatmap(
    price: float,
    *,
    atr: float | None = None,
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    bsl_level: float | None = None,
    ssl_level: float | None = None,
    structure: dict[str, Any] | None = None,
    special_signals: dict[str, Any] | None = None,
    funding_rate: float | None = None,
    sweeps: list[dict[str, Any]] | None = None,
    structure_confirmation: dict[str, Any] | None = None,
    coinglass_heatmap: dict[str, Any] | None = None,
) -> dict[str, Any]:
    price = _f(price)
    atr_v = _f(atr) if atr else price * 0.01
    if atr_v <= 0:
        atr_v = max(price * 0.01, 1e-8)
    highs = highs or []
    lows = lows or []
    structure = structure or {}
    special_signals = special_signals or {}
    sweeps = sweeps or []
    structure_confirmation = structure_confirmation or {}

    anchors_up = [x for x in [bsl_level, *(highs[-8:] if highs else [])] if x and x > price]
    anchors_dn = [x for x in [ssl_level, *(lows[-8:] if lows else [])] if x and x < price]

    zones: list[dict[str, Any]] = []

    if bsl_level and bsl_level > price:
        zones.append(
            {
                "side": "up",
                "price": round(_f(bsl_level), 8),
                "kind": "buy_side_liquidity",
                "source": "structure_bsl",
                "estimated": True,
                "intensity": _cluster_weight(_f(bsl_level), price, atr_v, anchors_up),
            }
        )
    if ssl_level and ssl_level < price:
        zones.append(
            {
                "side": "down",
                "price": round(_f(ssl_level), 8),
                "kind": "sell_side_liquidity",
                "source": "structure_ssl",
                "estimated": True,
                "intensity": _cluster_weight(_f(ssl_level), price, atr_v, anchors_dn),
            }
        )

    # Recent swing extremes as stop/liq magnets
    if highs:
        sh = max(highs[-20:])
        if sh > price:
            zones.append(
                {
                    "side": "up",
                    "price": round(sh, 8),
                    "kind": "swing_high_magnet",
                    "source": "price_action",
                    "estimated": True,
                    "intensity": _cluster_weight(sh, price, atr_v, anchors_up),
                }
            )
    if lows:
        sl = min(lows[-20:])
        if sl < price:
            zones.append(
                {
                    "side": "down",
                    "price": round(sl, 8),
                    "kind": "swing_low_magnet",
                    "source": "price_action",
                    "estimated": True,
                    "intensity": _cluster_weight(sl, price, atr_v, anchors_dn),
                }
            )

    for z in _lev_liq_levels(price):
        # Keep only levels within ~5 ATR for actionable heatmap
        if abs(z["price"] - price) > atr_v * 5.5:
            continue
        anchors = anchors_up if z["side"] == "up" else anchors_dn
        z["intensity"] = _cluster_weight(z["price"], price, atr_v, anchors)
        zones.append(z)

    # Optional CoinGlass modelled overlay (never treated as real book)
    cg_zones = []
    if coinglass_heatmap and isinstance(coinglass_heatmap, dict):
        for row in coinglass_heatmap.get("zones") or []:
            px = _f(row.get("price"))
            if px <= 0:
                continue
            side = "up" if px > price else "down"
            item = {
                "side": side,
                "price": px,
                "kind": "coinglass_modelled",
                "source": "coinglass_estimated",
                "estimated": True,
                "modelled": True,
                "intensity": _f(row.get("intensity"), 0.5),
            }
            zones.append(item)
            cg_zones.append(item)

    # Merge near-duplicates within 0.2 ATR — keep highest intensity
    zones.sort(key=lambda z: z["price"])
    merged: list[dict[str, Any]] = []
    for z in zones:
        if merged and abs(merged[-1]["price"] - z["price"]) <= atr_v * 0.2:
            if z.get("intensity", 0) >= merged[-1].get("intensity", 0):
                # Prefer structural sources when intensity similar
                if z.get("source") in {"structure_bsl", "structure_ssl"} or z["intensity"] > merged[-1]["intensity"]:
                    merged[-1] = z
            continue
        merged.append(z)

    up = [z for z in merged if z["side"] == "up" and z["price"] > price]
    down = [z for z in merged if z["side"] == "down" and z["price"] < price]

    def _pick_primary(cands: list[dict[str, Any]], prefer_sources: set[str]) -> dict[str, Any] | None:
        if not cands:
            return None
        structural = [z for z in cands if z.get("source") in prefer_sources]
        pool = structural or cands
        # Prefer higher intensity, then closer to price
        pool = sorted(
            pool,
            key=lambda z: (-z.get("intensity", 0), abs(z["price"] - price)),
        )
        return pool[0]

    nearest_up = _pick_primary(up, {"structure_bsl", "price_action"})
    nearest_down = _pick_primary(down, {"structure_ssl", "price_action"})
    # Rank lists for display (intensity then distance)
    up.sort(key=lambda z: (-z.get("intensity", 0), abs(z["price"] - price)))
    down.sort(key=lambda z: (-z.get("intensity", 0), abs(z["price"] - price)))

    # --- Directional hunt assessment ---
    bias = (structure.get("bias") or "unknown").lower()
    primary_sig = (special_signals.get("primary") or {}).get("id")
    fr = _f(funding_rate) if funding_rate is not None else None

    up_score = 0.0
    dn_score = 0.0
    if nearest_up:
        up_score += 0.35 * nearest_up.get("intensity", 0.5)
        up_dist = abs(nearest_up["price"] - price) / atr_v
        up_score += max(0.0, 0.35 - up_dist * 0.08)
    if nearest_down:
        dn_score += 0.35 * nearest_down.get("intensity", 0.5)
        dn_dist = abs(price - nearest_down["price"]) / atr_v
        dn_score += max(0.0, 0.35 - dn_dist * 0.08)

    if bias in {"bullish", "bull"}:
        up_score += 0.15
        dn_score += 0.05  # stop-hunt below then continue possible
    elif bias in {"bearish", "bear"}:
        dn_score += 0.15
        up_score += 0.05

    if primary_sig == "price_up_oi_up":
        up_score += 0.1
    elif primary_sig == "price_down_oi_up":
        dn_score += 0.1
    elif primary_sig == "price_up_oi_down":
        # short covering — often already mid-up move; upside magnet still relevant
        up_score += 0.05
    elif primary_sig == "price_down_oi_down":
        dn_score += 0.05

    if fr is not None:
        if fr >= 0.0005:  # long crowded → downside liq hunt risk
            dn_score += 0.12
        elif fr <= -0.0005:
            up_score += 0.12

    if up_score > dn_score + 0.05:
        likely_direction = "up_toward_liquidity"
        target_zone = nearest_up
        sweep_prob = min(0.92, max(0.15, up_score))
    elif dn_score > up_score + 0.05:
        likely_direction = "down_toward_liquidity"
        target_zone = nearest_down
        sweep_prob = min(0.92, max(0.15, dn_score))
    else:
        likely_direction = "two_sided_magnet"
        target_zone = nearest_up if (nearest_up and (not nearest_down or up_score >= dn_score)) else nearest_down
        sweep_prob = min(0.75, max(0.12, (up_score + dn_score) / 2))

    # Existing sweep + reversal confirmation
    sweep_seen = bool(sweeps)
    reversal_confirmed = bool(structure_confirmation.get("confirmed"))
    reversal = {
        "sweep_detected": sweep_seen,
        "sweeps": [{"side": s.get("side"), "level": s.get("level")} for s in sweeps],
        "structure_confirmation": structure_confirmation.get("confirmed", False),
        "reasons": structure_confirmation.get("reasons")
        or structure_confirmation.get("reason")
        or [],
        "reversal_ready": bool(sweep_seen and reversal_confirmed),
        "note": "Sweep alone never enough — need CHoCH/BOS/displacement confirmation",
    }

    example = {
        "current_price": round(price, 8),
        "upside_liquidity_zone": round(nearest_up["price"], 8) if nearest_up else None,
        "downside_liquidity_zone": round(nearest_down["price"], 8) if nearest_down else None,
    }

    return {
        "step": "4.3",
        "engine": "liquidation_heatmap_v1",
        "price": round(price, 8),
        "atr": round(atr_v, 8),
        "example": example,
        "nearest_up": nearest_up,
        "nearest_down": nearest_down,
        "zones_up": up[:6],
        "zones_down": down[:6],
        "zone_count": len(merged),
        "assessment": {
            "likely_direction": likely_direction,
            "target_zone": target_zone,
            "sweep_probability": round(sweep_prob, 3),
            "up_score": round(up_score, 3),
            "down_score": round(dn_score, 3),
            "structure_bias": bias,
        },
        "reversal": reversal,
        "data_quality": {
            "estimated": True,
            "modelled": True,
            "coinglass_zones": len(cg_zones),
            "is_real_exchange_liq_book": False,
            "disclaimer": DISCLAIMER,
        },
        "places_trade": False,
        "rule": "heatmap_estimated_not_real_liq_book",
        "disclaimer": DISCLAIMER,
    }
