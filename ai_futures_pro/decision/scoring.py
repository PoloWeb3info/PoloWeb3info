"""Step 5.2 — AI Scoring Model (initial engineering weights).

These weights are engineering defaults — NOT proven profitability weights.
Historical training + out-of-sample testing will revise them later.
"""

from __future__ import annotations

from typing import Any


# Initial engineering weight structure (sum = 100)
ENGINEERING_WEIGHTS: dict[str, float] = {
    "market_structure": 20.0,
    "price_action_candle": 15.0,
    "trend_momentum": 15.0,
    "liquidity_analysis": 15.0,
    "futures_intelligence": 15.0,
    "volume_order_flow": 10.0,
    "volatility_risk": 10.0,
}

assert abs(sum(ENGINEERING_WEIGHTS.values()) - 100.0) < 1e-6

CATEGORY_LABELS = {
    "market_structure": "Market Structure",
    "price_action_candle": "Price Action & Candle",
    "trend_momentum": "Trend & Momentum",
    "liquidity_analysis": "Liquidity Analysis",
    "futures_intelligence": "Futures Intelligence",
    "volume_order_flow": "Volume & Order Flow",
    "volatility_risk": "Volatility & Risk",
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def _side(decision: str) -> str:
    d = (decision or "WAIT").upper()
    if d in {"LONG", "SHORT", "WAIT"}:
        return d
    return "WAIT"


def _score_market_structure(report: dict[str, Any], decision: str) -> dict[str, Any]:
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or ((report.get("layers") or {}).get("price_action") or {}).get("structure")
        or {}
    )
    bias = (ms.get("bias") or "unknown").lower()
    regime = (ms.get("regime") or ms.get("trend_state") or "").lower()
    flags = ms.get("flags") or {}
    raw = 40.0
    notes: list[str] = [f"bias={bias}"]

    if bias in {"bullish", "bearish", "range"}:
        raw += 15
    if decision == "LONG" and bias == "bullish":
        raw += 25
        notes.append("structure_supports_long")
    elif decision == "SHORT" and bias == "bearish":
        raw += 25
        notes.append("structure_supports_short")
    elif decision in {"LONG", "SHORT"} and bias == "range":
        raw += 5
        notes.append("range_structure")
    elif decision in {"LONG", "SHORT"} and bias in {"bullish", "bearish"}:
        raw -= 20
        notes.append("structure_against_side")

    event_u = str(ms.get("event") or ms.get("last_event") or "").upper()
    if flags.get("bos") or flags.get("BOS") or "BOS" in event_u:
        raw += 8
        notes.append("bos")
    if flags.get("choch") or flags.get("CHoCH") or "CHOCH" in event_u:
        raw += 5
        notes.append("choch")
    if flags.get("trend_continuation"):
        raw += 4
        notes.append("continuation")
    if "trend" in regime or regime in {"trending", "impulse", "bullish", "bearish"}:
        raw += 5

    return {"raw": _clamp(raw), "notes": notes, "bias": bias}


def _score_price_action_candle(report: dict[str, Any], decision: str) -> dict[str, Any]:
    pc = report.get("pattern_context") or {}
    layers = report.get("layers") or {}
    behavior = layers.get("candle_behavior") or {}
    pc = pc or behavior.get("pattern_context") or {}
    psych = report.get("psychology") or behavior.get("psychology") or {}
    raw = 35.0
    notes: list[str] = []

    if pc.get("usable"):
        raw += 15
        notes.append("pattern_usable")
        pc_bias = (pc.get("bias") or "").lower()
        if decision == "LONG" and pc_bias in {"bull", "bullish"}:
            raw += 20
            notes.append("candle_bias_long")
        elif decision == "SHORT" and pc_bias in {"bear", "bearish"}:
            raw += 20
            notes.append("candle_bias_short")
        elif decision in {"LONG", "SHORT"} and pc_bias:
            raw -= 10
            notes.append("candle_bias_mismatch")
        raw += min(15.0, _f(pc.get("score")) / 8.0)

    mood = (
        psych.get("mood")
        or psych.get("label")
        or psych.get("side")
        or ""
    ).lower()
    if decision == "LONG" and any(k in mood for k in ("bull", "demand", "absorption")):
        raw += 8
        notes.append("psych_bull")
    if decision == "SHORT" and any(k in mood for k in ("bear", "supply", "distribution")):
        raw += 8
        notes.append("psych_bear")
    # Close-location strength when classic patterns are absent
    buyer = _f(psych.get("buyer_strength"), default=-1.0)
    seller = _f(psych.get("seller_strength"), default=-1.0)
    if decision == "LONG" and buyer >= 0.55:
        raw += 10
        notes.append("buyer_strength")
    elif decision == "SHORT" and seller >= 0.55:
        raw += 10
        notes.append("seller_strength")

    patterns = report.get("patterns") or behavior.get("patterns") or []
    if patterns:
        raw += min(10.0, 3.0 * len(patterns))
        notes.append(f"patterns={len(patterns)}")
    elif not pc.get("usable"):
        # Still credit clear rejection / momentum flags from anatomy psychology
        if decision == "LONG" and psych.get("rejection_down"):
            raw += 8
            notes.append("rejection_down")
        if decision == "SHORT" and psych.get("rejection_up"):
            raw += 8
            notes.append("rejection_up")
        if psych.get("momentum"):
            raw += 4
            notes.append("momentum_candle")

    # Structure entry candle (CHoCH/BOS) even when classic pattern context unused
    ms = report.get("market_structure") or report.get("structure") or {}
    ev = str(ms.get("event") or "").upper().replace(" ", "_")
    if decision == "LONG" and ("CHOCH_UP" in ev or "BOS_UP" in ev):
        raw += 12
        notes.append("structure_entry_long")
    elif decision == "SHORT" and ("CHOCH_DOWN" in ev or "BOS_DOWN" in ev):
        raw += 12
        notes.append("structure_entry_short")

    return {"raw": _clamp(raw), "notes": notes}


def _score_trend_momentum(report: dict[str, Any], decision: str) -> dict[str, Any]:
    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    ts = tech.get("tech_score") or {}
    mtf = report.get("multi_timeframe") or (report.get("layers") or {}).get("multi_timeframe") or {}
    cls = mtf.get("classification") or {}
    alignment = cls.get("alignment") or "unknown"
    raw = 35.0
    notes: list[str] = [f"tech_bias={ts.get('bias')}", f"mtf={alignment}"]

    bias = (ts.get("bias") or "").lower()
    if decision == "LONG" and bias in {"bull", "bullish"}:
        raw += 25
        raw += min(12.0, _f(ts.get("bull_families")) * 3)
    elif decision == "SHORT" and bias in {"bear", "bearish"}:
        raw += 25
        raw += min(12.0, _f(ts.get("bear_families")) * 3)
    elif decision == "WAIT":
        raw += 10
    elif bias in {"bull", "bear", "bullish", "bearish"}:
        raw -= 15
        notes.append("tech_against_side")

    opp = (cls.get("opportunity") or "").upper()
    if alignment == "aligned_trend":
        if opp == decision or decision == "WAIT":
            raw += 20
            notes.append("mtf_aligned")
        else:
            raw -= 10
    elif alignment == "partial_align":
        if opp == decision or decision == "WAIT":
            raw += 12
            notes.append("mtf_partial")
        else:
            raw += 4
    elif alignment == "counter_trend":
        # Counter-HTF is tradeable at reduced size — don't nuke the whole category
        if opp == decision:
            raw -= 8
            notes.append("mtf_counter_trend_ok")
        else:
            raw -= 20
            notes.append("mtf_counter_trend")
    elif alignment == "no_setup":
        # Entry TF may still confirm even when classifier says wait
        readings = mtf.get("readings") or mtf.get("stack") or []
        entry = None
        for row in readings if isinstance(readings, list) else []:
            if str(row.get("timeframe") or "").lower() in {"15m", "15"}:
                entry = row
                break
        ev = str((entry or {}).get("structure_event") or "").upper()
        if decision == "LONG" and ("BOS_UP" in ev.replace(" ", "_") or "CHOCH_UP" in ev.replace(" ", "_")):
            raw += 8
            notes.append("entry_tf_bos_long")
        elif decision == "SHORT" and (
            "BOS_DOWN" in ev.replace(" ", "_") or "CHOCH_DOWN" in ev.replace(" ", "_")
        ):
            raw += 8
            notes.append("entry_tf_bos_short")

    return {"raw": _clamp(raw), "notes": notes, "alignment": alignment}


def _score_liquidity(report: dict[str, Any], decision: str) -> dict[str, Any]:
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    sm = report.get("smart_money") or (report.get("layers") or {}).get("smart_money") or {}
    sc = liq.get("structure_confirmation") or sm.get("structure_confirmation") or {}
    raw = 40.0
    notes: list[str] = []

    if liq.get("entry_eligible"):
        raw += 20
        notes.append("entry_eligible")
    if liq.get("touch_only_blocked"):
        # Soft penalty — touch without sweep is common; do not keep every
        # otherwise-aligned setup permanently under the 70 place floor.
        mtf = report.get("multi_timeframe") or (report.get("layers") or {}).get(
            "multi_timeframe"
        ) or {}
        aligned = (mtf.get("classification") or {}).get("alignment") in {
            "aligned_trend",
            "partial_align",
        }
        ms = (
            report.get("market_structure")
            or report.get("structure")
            or {}
        )
        ev = str(ms.get("event") or "").upper().replace(" ", "_")
        structure_ok = (
            (decision == "LONG" and ("CHOCH_UP" in ev or "BOS_UP" in ev))
            or (decision == "SHORT" and ("CHOCH_DOWN" in ev or "BOS_DOWN" in ev))
        )
        if aligned or structure_ok:
            raw -= 5
            notes.append("touch_only_soft")
        else:
            raw -= 15
            notes.append("touch_only_blocked")

    sweeps = liq.get("sweeps") or []
    if decision == "LONG" and any(
        (s.get("side") or "").startswith("bull") or s.get("side") == "bullish_sweep"
        for s in sweeps
        if isinstance(s, dict)
    ):
        raw += 18
        notes.append("bullish_sweep")
    if decision == "SHORT" and any(
        (s.get("side") or "").startswith("bear") or s.get("side") == "bearish_sweep"
        for s in sweeps
        if isinstance(s, dict)
    ):
        raw += 18
        notes.append("bearish_sweep")

    if sc.get("ok") or sc.get("confirmed"):
        raw += 12
        notes.append("structure_confirmation")

    zone = (liq.get("premium_discount") or sm.get("premium_discount") or {}).get("zone")
    if decision == "LONG" and zone in {"discount", "equilibrium"}:
        raw += 8
        notes.append(f"zone={zone}")
    if decision == "SHORT" and zone in {"premium", "equilibrium"}:
        raw += 8
        notes.append(f"zone={zone}")

    # Soft credit when OB/FVG analysis is present (even before sweep confirm)
    obs = liq.get("order_blocks") or sm.get("order_blocks") or []
    fvgs = liq.get("fair_value_gaps") or sm.get("fair_value_gaps") or []
    if obs:
        raw += min(8.0, 2.0 * len(obs))
        notes.append(f"order_blocks={len(obs)}")
    if fvgs:
        unfilled = [f for f in fvgs if isinstance(f, dict) and f.get("unfilled")]
        raw += min(6.0, 1.5 * len(fvgs))
        if unfilled:
            notes.append(f"fvg_unfilled={len(unfilled)}")
        else:
            notes.append(f"fvg={len(fvgs)}")

    return {"raw": _clamp(raw), "notes": notes}


def _score_futures_intelligence(report: dict[str, Any], decision: str) -> dict[str, Any]:
    fi = report.get("futures_intel") or (report.get("layers") or {}).get("futures_intel") or {}
    special = report.get("special_signals") or fi.get("special_signals") or {}
    heatmap = report.get("liquidation_heatmap") or {}
    dq = report.get("data_quality") or fi.get("data_quality") or {}
    raw = 45.0
    notes: list[str] = []

    if not fi:
        return {
            "raw": 50.0,
            "notes": ["futures_deferred"],
            "evaluated": False,
        }

    if dq.get("cancel_signal") or fi.get("cancel_signal"):
        return {
            "raw": 5.0,
            "notes": ["critical_data_missing"],
            "evaluated": True,
        }

    taker = fi.get("taker_buy_sell") or {}
    cvd = fi.get("cvd") or {}
    book = fi.get("order_book") or {}
    funding = fi.get("funding") or {}
    oi = fi.get("oi") or {}
    ls = fi.get("long_short_ratio") or fi.get("long_short") or {}
    book_side = (book.get("side") or book.get("imbalance_side") or "").lower()
    if not book_side:
        imb = _f(book.get("imbalance"), default=0.0)
        if imb > 0.05:
            book_side = "bid_heavy"
        elif imb < -0.05:
            book_side = "ask_heavy"

    if decision == "LONG":
        if taker.get("aggressor") == "buyers":
            raw += 12
            notes.append("taker_buyers")
        if cvd.get("bias") in {"buy", "buyers", "bullish"}:
            raw += 10
            notes.append("cvd_buy")
        if book_side == "bid_heavy":
            raw += 8
            notes.append("book_bid")
        if oi.get("direction") in {"increasing", "up"}:
            raw += 8
            notes.append("oi_up")
        if (ls.get("bias") or "").lower() in {"short_heavy", "shorts"}:
            raw += 4
            notes.append("ls_contrarian")
        fr = funding.get("last_funding_rate")
        if fr is not None and _f(fr) > 0.0005:
            raw -= 12
            notes.append("long_crowding_funding")
    elif decision == "SHORT":
        if taker.get("aggressor") == "sellers":
            raw += 12
            notes.append("taker_sellers")
        if cvd.get("bias") in {"sell", "sellers", "bearish"}:
            raw += 10
            notes.append("cvd_sell")
        if book_side == "ask_heavy":
            raw += 8
            notes.append("book_ask")
        if oi.get("direction") in {"increasing", "up"}:
            raw += 8
            notes.append("oi_up")
        if (ls.get("bias") or "").lower() in {"long_heavy", "longs"}:
            raw += 4
            notes.append("ls_contrarian")
        fr = funding.get("last_funding_rate")
        if fr is not None and _f(fr) < -0.0005:
            raw -= 12
            notes.append("short_crowding_funding")
    else:
        raw += 5

    primary = (special.get("primary") or {}).get("id")
    if decision == "LONG" and primary == "price_up_oi_up":
        raw += 8
        notes.append("special_trend_support")
    if decision == "SHORT" and primary == "price_down_oi_up":
        raw += 8
        notes.append("special_new_shorts")
    crowd = special.get("crowding_risks") or []
    if decision == "LONG" and "long_crowding" in crowd:
        raw -= 15
    if decision == "SHORT" and "short_crowding" in crowd:
        raw -= 15

    rev = heatmap.get("reversal") or {}
    if rev.get("reversal_ready") and decision in {"LONG", "SHORT"}:
        raw += 5
        notes.append("heatmap_reversal_context")

    return {"raw": _clamp(raw), "notes": notes, "evaluated": True}


def _score_volume_order_flow(report: dict[str, Any], decision: str) -> dict[str, Any]:
    oflow = report.get("order_flow") or (report.get("layers") or {}).get("order_flow") or {}
    vol = report.get("volume") or {}
    raw = 40.0
    notes: list[str] = []

    rel = _f(vol.get("rel_volume") or oflow.get("rel_delta"))
    if rel >= 1.5:
        raw += 15
        notes.append("elevated_volume")
    elif rel >= 1.1:
        raw += 8
    elif vol.get("spike") or vol.get("elevated"):
        raw += 10
        notes.append("volume_spike")

    if decision == "LONG" and oflow.get("buy_pressure"):
        raw += 20
        notes.append("buy_pressure")
    elif decision == "SHORT" and oflow and not oflow.get("buy_pressure"):
        raw += 20
        notes.append("sell_pressure")
    elif decision in {"LONG", "SHORT"} and oflow:
        # mild mismatch
        if decision == "LONG" and oflow.get("buy_pressure") is False:
            raw -= 10
        if decision == "SHORT" and oflow.get("buy_pressure") is True:
            raw -= 10

    slope = oflow.get("cvd_slope")
    if slope is not None:
        if decision == "LONG" and _f(slope) > 0:
            raw += 10
        elif decision == "SHORT" and _f(slope) < 0:
            raw += 10
        elif decision in {"LONG", "SHORT"}:
            raw -= 5

    stf = report.get("spot_trade_freq") or (report.get("layers") or {}).get(
        "spot_trade_freq"
    ) or {}
    if stf.get("surge"):
        aggr = str(stf.get("aggressor") or "")
        if decision == "LONG" and aggr in {"buyers", "mixed", ""}:
            raw += 18
            notes.append(f"spot_freq_surge_x{stf.get('ratio')}")
        elif decision == "SHORT" and aggr in {"sellers", "mixed", ""}:
            raw += 18
            notes.append(f"spot_freq_surge_x{stf.get('ratio')}")
        else:
            notes.append("spot_freq_surge_aggr_mismatch")

    if not oflow and not vol and not stf:
        return {"raw": 50.0, "notes": ["volume_flow_deferred"], "evaluated": False}

    return {"raw": _clamp(raw), "notes": notes, "evaluated": True}


def _score_volatility_risk(report: dict[str, Any], decision: str) -> dict[str, Any]:
    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    vola = report.get("volatility") or {}
    mtf = report.get("multi_timeframe") or {}
    cls = mtf.get("classification") or {}
    risk_class = report.get("risk_class") or cls.get("risk_class") or "none"
    risk = report.get("risk") or {}
    raw = 50.0
    notes: list[str] = [f"risk_class={risk_class}"]

    atr = tech.get("indicators", {}).get("atr14")
    if atr is None:
        atr = vola.get("atr")
    last = _f(report.get("last_close"))
    if atr is not None and last > 0:
        atr_pct = abs(_f(atr)) / last * 100.0
        notes.append(f"atr_pct={atr_pct:.3f}")
        if 0.15 <= atr_pct <= 3.5:
            raw += 20
            notes.append("atr_tradeable")
        elif atr_pct < 0.08:
            raw -= 15
            notes.append("atr_too_tight")
        elif atr_pct > 6.0:
            raw -= 25
            notes.append("atr_abnormal")
        else:
            raw += 5

    regime = (tech.get("volatility_regime") or vola.get("regime") or "").lower()
    if regime in {"normal", "balanced", "moderate"}:
        raw += 8
    elif regime in {"high", "extreme", "shock"}:
        raw -= 15
        notes.append("high_vol_regime")

    if risk_class == "standard":
        raw += 15
    elif risk_class == "reduced_size":
        raw += 5
    elif risk_class == "counter_trend_elevated":
        # Size already cut via risk_size_mult — don't double-nuke the whole score
        raw -= 12
        notes.append("counter_trend_elevated")
    elif risk_class in {"none", "", None}:
        raw -= 5
        notes.append("risk_class_unset")

    if risk.get("allowed") is False:
        raw -= 25
        notes.append("risk_disallows")
    rr = risk.get("reward_risk_tp1")
    if rr is not None:
        if _f(rr) >= 2.0:
            raw += 12
            notes.append("rr_ge_1_to_2")
        elif _f(rr) >= 1.5:
            raw += 4
            notes.append("rr_below_1_to_2")
        else:
            raw -= 12
            notes.append("rr_weak")

    if decision == "WAIT":
        raw = min(raw, 55.0)

    return {"raw": _clamp(raw), "notes": notes}


_CATEGORY_FNS = {
    "market_structure": _score_market_structure,
    "price_action_candle": _score_price_action_candle,
    "trend_momentum": _score_trend_momentum,
    "liquidity_analysis": _score_liquidity,
    "futures_intelligence": _score_futures_intelligence,
    "volume_order_flow": _score_volume_order_flow,
    "volatility_risk": _score_volatility_risk,
}


def compute_ai_score(
    report: dict[str, Any] | None = None,
    *,
    decision: str | None = None,
    weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compute weighted AI score from analysis layers.

    Returns total 0–100 plus per-category breakdown.
    Does not place trades by itself.
    """
    report = dict(report or {})
    decision = _side(decision or report.get("decision") or "WAIT")
    w = dict(ENGINEERING_WEIGHTS)
    if weights:
        w.update({k: float(v) for k, v in weights.items() if k in w})
        # renormalize if custom weights don't sum to 100
        s = sum(w.values())
        if s > 0 and abs(s - 100.0) > 1e-6:
            w = {k: v * 100.0 / s for k, v in w.items()}

    categories: dict[str, Any] = {}
    total = 0.0
    for key, weight in w.items():
        fn = _CATEGORY_FNS[key]
        detail = fn(report, decision)
        raw = _clamp(_f(detail.get("raw"), 50.0))
        contribution = round(raw / 100.0 * weight, 4)
        categories[key] = {
            "label": CATEGORY_LABELS[key],
            "weight": weight,
            "raw": round(raw, 3),
            "contribution": contribution,
            "notes": detail.get("notes") or [],
            "evaluated": detail.get("evaluated", True),
        }
        total += contribution

    total = round(_clamp(total), 3)
    return {
        "step": "5.2",
        "engine": "ai_scoring_model_v1",
        "decision": decision,
        "total": total,
        "max_total": 100.0,
        "categories": categories,
        "weights": dict(w),
        "weight_type": "engineering_initial",
        "not_profitability_proven": True,
        "trainable": True,
        "rule": "engineering_weights_pending_oos_training",
        "note": (
            "প্রাথমিক Engineering Weight — প্রমাণিত Profitability Weight নয়; "
            "Historical Training ও Out-of-sample Testing-এর মাধ্যমে পরিবর্তন হবে"
        ),
    }
