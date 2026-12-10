"""Upgrade 4 — Market Regime Engine (per-coin).

Detect each coin's market condition separately and route strategy:

  Trending        → Pullback Strategy
  Ranging         → Validated Range Strategy
  Reversal        → Reversal Confirmation
  High Volatility → Reduce Risk / WAIT

Stops applying one shared entry logic to every coin.
"""

from __future__ import annotations

from typing import Any

ENGINE_NAME = "market_regime_engine_v1"

REGIME_TRENDING = "trending"
REGIME_RANGING = "ranging"
REGIME_REVERSAL = "reversal"
REGIME_HIGH_VOL = "high_volatility"

# Routing table (user Upgrade 4)
REGIME_ROUTES: dict[str, dict[str, Any]] = {
    REGIME_TRENDING: {
        "strategy": "pullback",
        "strategy_family": "trend_pullback",
        "strategy_id": "trend_pullback",
        "action": "pullback_strategy",
        "allow_entry": True,
        "risk_size_mult": 1.0,
        "note": "Trending → Pullback Strategy",
    },
    REGIME_RANGING: {
        "strategy": "validated_range",
        "strategy_family": "range_trading",
        "strategy_id": "range_trading",
        "action": "validated_range_strategy",
        "allow_entry": True,  # still needs validation_stage live_eligible for live
        "requires_validation": True,
        "risk_size_mult": 0.75,
        "note": "Ranging → Validated Range Strategy only",
    },
    REGIME_REVERSAL: {
        "strategy": "reversal_confirmation",
        "strategy_family": "liquidity_reversal",
        "strategy_id": "liquidity_reversal",
        "action": "reversal_confirmation",
        "allow_entry": True,
        "risk_size_mult": 0.85,
        "note": "Reversal → Reversal Confirmation (sweep+reclaim)",
    },
    REGIME_HIGH_VOL: {
        "strategy": "reduce_risk_or_wait",
        "strategy_family": None,
        "strategy_id": None,
        "action": "reduce_risk_or_wait",
        "allow_entry": False,
        "risk_size_mult": 0.35,
        "note": "High Volatility → Reduce Risk / WAIT",
    },
}


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _layers(report: dict[str, Any]) -> dict[str, Any]:
    return report.get("layers") if isinstance(report.get("layers"), dict) else {}


def _structure(report: dict[str, Any]) -> dict[str, Any]:
    return (
        report.get("market_structure")
        or report.get("structure")
        or (_layers(report).get("price_action") or {}).get("structure")
        or {}
    )


def _mtf(report: dict[str, Any]) -> dict[str, Any]:
    return (report.get("multi_timeframe") or {}).get("classification") or {}


def classify_regime(report: dict[str, Any] | None = None) -> dict[str, Any]:
    """Per-coin regime from structure + MTF + ATR volatility (not one global rule)."""
    report = report or {}
    ms = _structure(report)
    tech = report.get("technical") or _layers(report).get("technical") or {}
    vola = report.get("volatility") or {}
    ind = tech.get("indicators") or tech
    last = _f(report.get("last_close"))
    atr = _f(ind.get("atr14")) or _f(vola.get("atr"))
    atr_pct = (atr / last * 100.0) if atr and last else None
    adx = _f(ind.get("adx14") or ind.get("adx") or tech.get("adx"))

    regime_raw = str(
        ms.get("regime")
        or ms.get("trend_state")
        or tech.get("volatility_regime")
        or vola.get("regime")
        or ""
    ).lower()
    bias = str(ms.get("bias") or "").lower()
    event = str(ms.get("event") or ms.get("structure_event") or "").upper()
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-8:]]
    flags = ms.get("flags") if isinstance(ms.get("flags"), dict) else {}
    mtf = _mtf(report)
    align = str(mtf.get("alignment") or "").lower()
    gates = mtf.get("gates") if isinstance(mtf.get("gates"), dict) else {}
    macro_1d = str(gates.get("macro_1d") or "").lower()
    primary_4h = str(gates.get("primary_4h") or "").lower()

    vola_regime = str(vola.get("regime") or tech.get("volatility_regime") or "").lower()
    evidence: list[str] = []
    scores = {
        REGIME_HIGH_VOL: 0.0,
        REGIME_REVERSAL: 0.0,
        REGIME_TRENDING: 0.0,
        REGIME_RANGING: 0.0,
    }

    # --- High volatility ---
    if regime_raw in {"high", "extreme", "shock", "high_volatility", "expansion"}:
        scores[REGIME_HIGH_VOL] += 3.0
        evidence.append(f"raw:{regime_raw}")
    if vola_regime in {"expansion", "high", "extreme"}:
        scores[REGIME_HIGH_VOL] += 2.0
        evidence.append(f"vola:{vola_regime}")
    if atr_pct is not None and atr_pct >= 3.5:
        scores[REGIME_HIGH_VOL] += 3.0
        evidence.append(f"atr_pct:{atr_pct:.2f}")
    elif atr_pct is not None and atr_pct >= 2.5 and vola_regime == "expansion":
        scores[REGIME_HIGH_VOL] += 2.0
        evidence.append("atr_expansion")

    # --- Reversal ---
    if "CHOCH" in event:
        scores[REGIME_REVERSAL] += 3.0
        evidence.append(f"event:{event}")
    if flags.get("trend_reversal") or str(ms.get("trend_state") or "").startswith(
        "reversal"
    ):
        scores[REGIME_REVERSAL] += 2.5
        evidence.append("trend_reversal_flag")
    if "HH" in labels[-4:] and "LL" in labels[-4:]:
        scores[REGIME_REVERSAL] += 1.5
        evidence.append("mixed_HH_LL")
    if regime_raw in {"reversal"}:
        scores[REGIME_REVERSAL] += 3.0
        evidence.append("raw:reversal")
    # Sweep context soft-boosts reversal (family still needs reclaim)
    liq = report.get("liquidity") or _layers(report).get("liquidity") or {}
    sweeps = liq.get("sweeps") or []
    if sweeps:
        scores[REGIME_REVERSAL] += 1.0
        evidence.append("liquidity_sweep_present")

    # --- Trending ---
    if regime_raw.startswith("continuation") or "trend" in regime_raw:
        scores[REGIME_TRENDING] += 3.0
        evidence.append(f"raw_trend:{regime_raw}")
    if bias in {"bullish", "bearish", "bull", "bear"}:
        scores[REGIME_TRENDING] += 2.0
        evidence.append(f"bias:{bias}")
    if flags.get("trend_continuation") or str(ms.get("trend_state") or "").startswith(
        "continuation"
    ):
        scores[REGIME_TRENDING] += 2.0
        evidence.append("continuation")
    if align in {"aligned_trend", "partial_align"}:
        scores[REGIME_TRENDING] += 1.5
        evidence.append(f"mtf:{align}")
    if macro_1d and primary_4h and macro_1d == primary_4h and macro_1d in {
        "bullish",
        "bearish",
    }:
        scores[REGIME_TRENDING] += 1.5
        evidence.append("1d_4h_aligned")
    if adx is not None and adx >= 25:
        scores[REGIME_TRENDING] += 1.5
        evidence.append(f"adx:{adx:.1f}")
    if any(x in labels[-4:] for x in ("HH", "HL")) and bias in {
        "bullish",
        "bull",
        "",
    }:
        scores[REGIME_TRENDING] += 0.5
    if any(x in labels[-4:] for x in ("LL", "LH")) and bias in {
        "bearish",
        "bear",
        "",
    }:
        scores[REGIME_TRENDING] += 0.5

    # --- Ranging ---
    if regime_raw in {"range", "ranging", "sideways", "compression", "consolidation"}:
        scores[REGIME_RANGING] += 3.0
        evidence.append(f"raw_range:{regime_raw}")
    if bias in {"range", "ranging", "sideways"}:
        scores[REGIME_RANGING] += 2.5
        evidence.append("bias_range")
    if flags.get("range_market") or flags.get("consolidation"):
        scores[REGIME_RANGING] += 2.0
        evidence.append("range_flag")
    if atr_pct is not None and atr_pct < 0.6:
        scores[REGIME_RANGING] += 2.0
        evidence.append("low_atr")
    if adx is not None and adx < 18:
        scores[REGIME_RANGING] += 1.5
        evidence.append(f"adx_low:{adx:.1f}")
    if align in {"neutral", "mixed", "range", "unclear"}:
        scores[REGIME_RANGING] += 1.0

    # Pick winner (high_vol / reversal take priority on ties via ordering)
    order = [REGIME_HIGH_VOL, REGIME_REVERSAL, REGIME_TRENDING, REGIME_RANGING]
    best = max(order, key=lambda k: (scores[k], -order.index(k)))
    # If everything near zero → ranging (don't invent trend)
    if scores[best] < 1.0:
        best = REGIME_RANGING
        evidence.append("fallback_ranging_low_confidence")

    confidence = "high" if scores[best] >= 4.0 else ("medium" if scores[best] >= 2.0 else "low")
    return {
        "regime": best,
        "scores": {k: round(v, 3) for k, v in scores.items()},
        "confidence": confidence,
        "bias": bias or None,
        "event": event or None,
        "atr_pct": round(atr_pct, 4) if atr_pct is not None else None,
        "adx": round(adx, 3) if adx is not None else None,
        "raw": regime_raw or None,
        "evidence": evidence[:12],
        "symbol": report.get("symbol"),
    }


def route_regime(
    regime: str,
    *,
    strategy_validation: dict[str, Any] | None = None,
    live_mode: bool = False,
) -> dict[str, Any]:
    """Map regime → strategy action; enforce validated-range for ranging live."""
    r = str(regime or "").lower()
    route = dict(REGIME_ROUTES.get(r) or REGIME_ROUTES[REGIME_RANGING])
    route["regime"] = r

    # High vol hard WAIT (unless later overridden with exceptional sweep path)
    if r == REGIME_HIGH_VOL:
        route["allow_entry"] = False
        route["wait_reason"] = "high_volatility_reduce_risk_wait"
        return route

    # Ranging requires validated strategy before live
    if r == REGIME_RANGING:
        sid = route.get("strategy_id") or "range_trading"
        row = (strategy_validation or {}).get(sid) or {}
        stage = str(row.get("validation_stage") or "pending_backtest")
        live_ok = bool(row.get("live_eligible")) and stage == "live_eligible"
        route["validation_stage"] = stage
        route["live_eligible"] = live_ok
        if live_mode and not live_ok:
            route["allow_entry"] = False
            route["wait_reason"] = "ranging_strategy_not_validated"
        return route

    return route


def run_market_regime_engine(
    report: dict[str, Any] | None = None,
    *,
    strategy_validation: dict[str, Any] | None = None,
    live_mode: bool = False,
    paper_mode: bool = True,
    allow_high_vol_sweep_exception: bool = True,
) -> dict[str, Any]:
    """Full Market Regime Engine — detect + route per coin."""
    report = dict(report or {})
    classified = classify_regime(report)
    regime = classified["regime"]
    route = route_regime(
        regime,
        strategy_validation=strategy_validation,
        live_mode=live_mode,
    )

    # Optional: high-vol with clear liquidity sweep → allow reversal family at reduced size
    sweep_exception = False
    if (
        regime == REGIME_HIGH_VOL
        and allow_high_vol_sweep_exception
    ):
        liq = report.get("liquidity") or _layers(report).get("liquidity") or {}
        sweeps = liq.get("sweeps") or []
        if sweeps or bool(liq.get("entry_eligible")):
            sweep_exception = True
            route = {
                **REGIME_ROUTES[REGIME_REVERSAL],
                "regime": REGIME_HIGH_VOL,
                "action": "high_vol_sweep_reversal_reduced",
                "allow_entry": True,
                "risk_size_mult": 0.35,
                "note": "High vol + sweep → reduced-size reversal only",
                "wait_reason": None,
                "high_vol_exception": True,
            }

    allow = bool(route.get("allow_entry"))
    wait_reason = route.get("wait_reason")
    if not allow and not wait_reason:
        wait_reason = f"regime_{regime}_blocks_entry"

    return {
        "ok": True,
        "engine": ENGINE_NAME,
        "symbol": report.get("symbol"),
        "regime": regime,
        "classification": classified,
        "route": route,
        "strategy": route.get("strategy"),
        "strategy_family": route.get("strategy_family"),
        "strategy_id": route.get("strategy_id"),
        "action": route.get("action"),
        "allow_entry": allow,
        "risk_size_mult": float(route.get("risk_size_mult") or 1.0),
        "wait_reason": wait_reason if not allow else None,
        "high_vol_sweep_exception": sweep_exception,
        "live_mode": bool(live_mode),
        "paper_mode": bool(paper_mode),
        "tradeable_regime": allow,
        # Compat with advanced_entry.detect_market_regime shape
        "bias": classified.get("bias"),
        "event": classified.get("event"),
        "atr_pct": classified.get("atr_pct"),
        "raw": classified.get("raw"),
        "step": 1,
        "name": "market_regime",
        "rule": "per_coin_regime_routes_strategy_not_one_logic_for_all",
        "note": (
            "Trending→Pullback; Ranging→Validated Range; "
            "Reversal→Confirmation; High Vol→Reduce Risk/WAIT"
        ),
        "fills_invented": False,
    }
