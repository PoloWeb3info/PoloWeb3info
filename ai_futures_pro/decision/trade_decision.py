"""Step 5.3 — Trade Decision classification + structured AI output.

Initial classification thresholds — must be validated via backtest
before live trading. Output schema is the contract; values are live-derived.
"""

from __future__ import annotations

from typing import Any


# Live thresholds — entry only at ≥75; below that is watch / no-trade.
THRESHOLDS = {
    "strong_setup_min": 85.0,
    "qualified_setup_min": 75.0,
    "watch_wait_min": 60.0,
}

CLASSIFICATION = {
    "strong_setup_candidate": {
        "id": "strong_setup_candidate",
        "label": "Strong Setup Candidate",
        "min": 85.0,
        "max": 100.0,
        "tradeable": True,
    },
    "qualified_setup": {
        "id": "qualified_setup",
        "label": "Qualified Setup",
        "min": 75.0,
        "max": 84.999,
        "tradeable": True,
    },
    "watch_wait": {
        "id": "watch_wait",
        "label": "Watch / Wait",
        "min": 60.0,
        "max": 74.999,
        "tradeable": False,
    },
    "no_trade": {
        "id": "no_trade",
        "label": "No Trade",
        "min": 0.0,
        "max": 59.999,
        "tradeable": False,
    },
}


def classify_setup_score(score: float) -> dict[str, Any]:
    """Map setup_score → Strong / Qualified / Watch / No Trade."""
    s = float(score or 0)
    if s >= THRESHOLDS["strong_setup_min"]:
        band = CLASSIFICATION["strong_setup_candidate"]
    elif s >= THRESHOLDS["qualified_setup_min"]:
        band = CLASSIFICATION["qualified_setup"]
    elif s >= THRESHOLDS["watch_wait_min"]:
        band = CLASSIFICATION["watch_wait"]
    else:
        band = CLASSIFICATION["no_trade"]
    return {
        **band,
        "setup_score": round(s, 3),
        "threshold_type": "initial_pending_backtest",
        "note": (
            "প্রাথমিক Classification Threshold — Live Trading-এর আগে "
            "Backtest-এ যাচাই করতে হবে"
        ),
    }


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _market_trend(report: dict[str, Any]) -> str:
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or ((report.get("layers") or {}).get("price_action") or {}).get("structure")
        or {}
    )
    bias = (ms.get("bias") or "").lower()
    if bias in {"bullish", "bull"}:
        return "BULLISH"
    if bias in {"bearish", "bear"}:
        return "BEARISH"
    if bias in {"range", "ranging", "sideways"}:
        return "RANGE"
    # Fallback: MTF / tech
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    opp = (mtf.get("opportunity") or "").upper()
    if opp in {"LONG", "SHORT"}:
        return "BULLISH" if opp == "LONG" else "BEARISH"
    tech = ((report.get("technical") or {}).get("tech_score") or {}).get("bias") or ""
    if tech in {"bull", "bullish"}:
        return "BULLISH"
    if tech in {"bear", "bearish"}:
        return "BEARISH"
    return "UNKNOWN"


def candle_entry_quality(
    report: dict[str, Any], decision: str
) -> dict[str, Any]:
    """Which 15m candle confirmation allows entry — blocks HH/supply chase.

    Accept LONG only with pullback / rejection / demand context — not Marubozu
    continuation into a higher-high supply zone (common lose chase).
    """
    if decision not in {"LONG", "SHORT"}:
        return {"ok": False, "reason": "no_side", "confirm": None}

    beh = (
        report.get("candle_behavior")
        or ((report.get("layers") or {}).get("candle_behavior") or {})
    )
    pc = report.get("pattern_context") or beh.get("pattern_context") or {}
    loc = beh.get("location") or {}
    zone = str(loc.get("zone") or pc.get("zone") or "unknown").lower()
    anat = beh.get("anatomy") or report.get("anatomy") or {}
    psy = beh.get("psychology") or {}
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or ((report.get("layers") or {}).get("price_action") or {}).get("structure")
        or {}
    )
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-6:]]
    event = str(ms.get("event") or ms.get("structure_event") or "").upper()
    trend_state = str(ms.get("trend_state") or "").lower()
    primary = (pc.get("primary") or {}) if isinstance(pc, dict) else {}
    pname = str(primary.get("name") or "")
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    gates = mtf.get("gates") or {}
    h1_setup = str(gates.get("setup_1h") or "")
    pullback = h1_setup == "pullback" or bool(
        (mtf.get("narrative") and any("Pullback" in str(x) for x in (mtf.get("narrative") or [])))
    )
    recent_hl = "HL" in labels[-3:]
    recent_lh = "LH" in labels[-3:]
    recent_hh = labels[-1:] == ["HH"] or (
        "HH" in labels[-2:] and trend_state.startswith("continuation")
    )
    recent_ll = labels[-1:] == ["LL"] or (
        "LL" in labels[-2:] and trend_state.startswith("continuation")
    )
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    sweeps = liq.get("sweeps") or []
    bull_sweep = any(s.get("side") == "bullish_sweep" for s in sweeps)
    bear_sweep = any(s.get("side") == "bearish_sweep" for s in sweeps)
    reject_buy = bool(psy.get("rejection_down") or anat.get("rejection_down"))
    reject_sell = bool(psy.get("rejection_up") or anat.get("rejection_up"))
    momentum_name = pname in {"Marubozu", "Three Soldiers", "Three Crows"}
    reclaim_names = {
        "Bullish Engulfing",
        "Bearish Engulfing",
        "Hammer",
        "Shooting Star",
        "Pin Bar",
        "Morning Star",
        "Evening Star",
    }

    stf = (
        report.get("spot_trade_freq")
        or ((report.get("layers") or {}).get("spot_trade_freq") or {})
    )
    spot_surge = bool(stf.get("surge"))
    spot_aggr = str(stf.get("aggressor") or "")

    if decision == "LONG":
        # HH/supply Marubozu is chase — unless Spot tape ≥3× baseline breakout
        if zone == "supply" and (momentum_name or recent_hh):
            if spot_surge and spot_aggr in {"buyers", "mixed", ""}:
                return {
                    "ok": True,
                    "reason": "spot_freq_breakout_confirm",
                    "confirm": "spot_trade_freq_surge",
                    "zone": zone,
                    "labels": labels,
                    "pattern": pname,
                    "spot_tps": stf.get("current_tps"),
                    "spot_ratio": stf.get("ratio"),
                }
            return {
                "ok": False,
                "reason": "long_chase_hh_supply",
                "confirm": pname or event or zone,
                "zone": zone,
                "labels": labels,
                "pattern": pname,
            }
        if pc.get("zone_aligned") is False and momentum_name:
            return {
                "ok": False,
                "reason": "long_marubozu_zone_against",
                "confirm": pname,
                "zone": zone,
            }
        # Accepted candle / structure confirms
        if reject_buy and zone in {"demand", "compressed", "mid_range"}:
            return {"ok": True, "reason": "rejection_down", "confirm": "rejection_down", "zone": zone}
        if pname in reclaim_names and zone in {"demand", "compressed", "mid_range"}:
            return {"ok": True, "reason": "reclaim_pattern", "confirm": pname, "zone": zone}
        if bull_sweep and (liq.get("entry_eligible") or recent_hl or pullback):
            return {"ok": True, "reason": "bullish_sweep", "confirm": "bullish_sweep", "zone": zone}
        if event in {"CHOCH_UP", "BOS_UP"} and (pullback or recent_hl) and zone != "supply":
            return {
                "ok": True,
                "reason": "structure_after_pullback",
                "confirm": event,
                "zone": zone,
            }
        if zone == "demand" and (pc.get("usable") or reject_buy):
            return {"ok": True, "reason": "demand_zone_entry", "confirm": pname or "demand", "zone": zone}
        return {
            "ok": False,
            "reason": "long_no_entry_candle_confirm",
            "confirm": pname or event or None,
            "zone": zone,
            "labels": labels,
            "need": "pullback_hl_or_rejection_or_demand_not_hh_marubozu",
        }

    # SHORT
    if zone == "demand" and (momentum_name or recent_ll):
        if spot_surge and spot_aggr in {"sellers", "mixed", ""}:
            return {
                "ok": True,
                "reason": "spot_freq_breakout_confirm",
                "confirm": "spot_trade_freq_surge",
                "zone": zone,
                "labels": labels,
                "pattern": pname,
                "spot_tps": stf.get("current_tps"),
                "spot_ratio": stf.get("ratio"),
            }
        return {
            "ok": False,
            "reason": "short_chase_ll_demand",
            "confirm": pname or event or zone,
            "zone": zone,
            "labels": labels,
            "pattern": pname,
        }
    if pc.get("zone_aligned") is False and momentum_name:
        return {
            "ok": False,
            "reason": "short_marubozu_zone_against",
            "confirm": pname,
            "zone": zone,
        }
    if reject_sell and zone in {"supply", "compressed", "mid_range"}:
        return {"ok": True, "reason": "rejection_up", "confirm": "rejection_up", "zone": zone}
    if pname in reclaim_names and zone in {"supply", "compressed", "mid_range"}:
        return {"ok": True, "reason": "reclaim_pattern", "confirm": pname, "zone": zone}
    if bear_sweep and (liq.get("entry_eligible") or recent_lh or pullback):
        return {"ok": True, "reason": "bearish_sweep", "confirm": "bearish_sweep", "zone": zone}
    if event in {"CHOCH_DOWN", "BOS_DOWN"} and (pullback or recent_lh) and zone != "demand":
        return {
            "ok": True,
            "reason": "structure_after_pullback",
            "confirm": event,
            "zone": zone,
        }
    if zone == "supply" and (pc.get("usable") or reject_sell):
        return {"ok": True, "reason": "supply_zone_entry", "confirm": pname or "supply", "zone": zone}
    return {
        "ok": False,
        "reason": "short_no_entry_candle_confirm",
        "confirm": pname or event or None,
        "zone": zone,
        "labels": labels,
        "need": "pullback_lh_or_rejection_or_supply_not_ll_marubozu",
    }


def _entry_confirmation(report: dict[str, Any], decision: str) -> bool:
    if decision not in {"LONG", "SHORT"}:
        return False
    if report.get("signal_cancelled") or (report.get("data_quality") or {}).get(
        "cancel_signal"
    ):
        return False
    confs = report.get("confirmations") or []
    conf_ok = sum(1 for c in confs if c.get("ok"))
    if conf_ok < 3:
        return False
    candle = candle_entry_quality(report, decision)
    report["_candle_entry"] = candle
    if not candle.get("ok"):
        return False
    # Real candle confirm supersedes liquidity touch-only soft flag.
    # (Old order vetoed good Pin/CHoCH entries whenever score was still <75.)
    ai = report.get("ai_score") or report.get("scoring") or {}
    setup_score = _f(ai.get("total") if isinstance(ai, dict) else None)
    if setup_score is None:
        setup_score = _f(report.get("score"), 0.0) or 0.0
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    aligned = mtf.get("alignment") in {"aligned_trend", "partial_align"}
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    if (
        liq.get("touch_only_blocked")
        and not aligned
        and conf_ok < 5
        and setup_score < THRESHOLDS["qualified_setup_min"]
    ):
        return False
    return True


def _estimate_rr_and_invalidation(
    report: dict[str, Any],
    decision: str,
    *,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
) -> tuple[float | None, float | None]:
    """Return (risk_reward, invalidation). Prefer plan/risk; else ATR estimate."""
    last = _f(report.get("last_close"))
    if risk and risk.get("reward_risk_tp1") is not None:
        rr = _f(risk.get("reward_risk_tp1"))
        inv = _f((plan or {}).get("stop_loss")) if plan else None
        return rr, inv

    if plan and plan.get("stop_loss") is not None and last:
        sl = _f(plan.get("stop_loss"))
        tps = plan.get("take_profits") or []
        tp1 = _f((tps[0] or {}).get("price")) if tps else None
        if sl is not None and tp1 is not None and abs(last - sl) > 0:
            return abs(tp1 - last) / abs(last - sl), sl

    if decision not in {"LONG", "SHORT"} or not last:
        return None, None

    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    atr = _f((tech.get("indicators") or {}).get("atr14"))
    if atr is None:
        atr = _f((report.get("volatility") or {}).get("atr"))
    if atr is None or atr <= 0:
        atr = last * 0.01

    from ai_futures_pro.engine.position_plan import build_scaled_plan

    est = build_scaled_plan(decision, last, atr).to_dict()
    sl = _f(est.get("stop_loss"))
    tp1 = _f((est.get("take_profits") or [{}])[0].get("price"))
    if sl is None or tp1 is None or abs(last - sl) <= 0:
        return None, sl
    return round(abs(tp1 - last) / abs(last - sl), 3), sl


def _build_reasons(report: dict[str, Any], decision: str, market_trend: str) -> list[str]:
    reasons: list[str] = []
    if market_trend == "BULLISH":
        reasons.append("Bullish market structure")
    elif market_trend == "BEARISH":
        reasons.append("Bearish market structure")
    elif market_trend == "RANGE":
        reasons.append("Range market structure")

    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    sweeps = liq.get("sweeps") or []
    if any(s.get("side") == "bullish_sweep" for s in sweeps):
        reasons.append("Liquidity sweep")
    elif any(s.get("side") == "bearish_sweep" for s in sweeps):
        reasons.append("Liquidity sweep")
    elif liq.get("entry_eligible"):
        reasons.append("Liquidity setup eligible")

    vol = report.get("volume") or {}
    oflow = report.get("order_flow") or (report.get("layers") or {}).get("order_flow") or {}
    if decision == "LONG" and (
        oflow.get("buy_pressure") or (vol.get("rel_volume") or 0) >= 1.2
    ):
        reasons.append("Positive volume confirmation")
    elif decision == "SHORT" and (
        (oflow and not oflow.get("buy_pressure")) or (vol.get("rel_volume") or 0) >= 1.2
    ):
        reasons.append("Negative volume confirmation")

    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    if mtf.get("alignment") in {"aligned_trend", "partial_align"}:
        reasons.append("Higher timeframe alignment")
    elif mtf.get("alignment") == "counter_trend":
        reasons.append("Counter-trend MTF risk")

    pc = report.get("pattern_context") or {}
    if pc.get("usable"):
        reasons.append("Candle pattern context usable")

    stf = report.get("spot_trade_freq") or ((report.get("layers") or {}).get("spot_trade_freq") or {})
    if stf.get("surge"):
        reasons.append(
            f"Spot trade-freq surge x{stf.get('ratio')} "
            f"({stf.get('current_tps')}/s vs {stf.get('baseline_tps')}/s)"
        )

    special = report.get("special_signals") or {}
    primary = (special.get("primary") or {}).get("id")
    if primary:
        reasons.append(f"Futures context: {primary}")

    # Deduplicate while preserving order
    seen: set[str] = set()
    out: list[str] = []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            out.append(r)
    # Always surface engine reasons briefly if empty
    if not out:
        for r in report.get("reasons") or []:
            if isinstance(r, str) and r not in seen:
                out.append(r.replace("_", " "))
                if len(out) >= 4:
                    break
    return out[:8]


def build_trade_decision(
    report: dict[str, Any] | None = None,
    *,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build Step 5.3 trade decision output (schema example shape)."""
    report = dict(report or {})
    decision = (report.get("decision") or "WAIT").upper()
    if decision not in {"LONG", "SHORT", "WAIT"}:
        decision = "WAIT"

    ai = report.get("ai_score") or report.get("scoring") or {}
    setup_score = _f(ai.get("total") if isinstance(ai, dict) else None)
    if setup_score is None:
        setup_score = _f(report.get("score"), 0.0) or 0.0

    band = classify_setup_score(setup_score)
    market_trend = _market_trend(report)
    candle = candle_entry_quality(report, decision)
    entry_ok = _entry_confirmation(report, decision)
    # Prefer the quality dict produced inside _entry_confirmation when present
    candle = report.get("_candle_entry") or candle
    rr, invalidation = _estimate_rr_and_invalidation(
        report, decision, plan=plan, risk=risk
    )
    reasons = _build_reasons(report, decision, market_trend)
    if not entry_ok and candle.get("ok") is False and candle.get("reason"):
        reasons = ([f"Entry blocked: {candle.get('reason')}"] + reasons)[:8]
    elif entry_ok and candle.get("confirm"):
        reasons = ([f"Entry candle: {candle.get('confirm')}"] + reasons)[:8]

    # Tradeable only for Strong/Qualified + side + entry confirmation
    tradeable_band = bool(band.get("tradeable"))
    should_trade = (
        tradeable_band
        and decision in {"LONG", "SHORT"}
        and entry_ok
        and not report.get("signal_cancelled")
    )

    # Schema fields (example contract)
    output = {
        "symbol": report.get("symbol"),
        "decision": decision,
        "setup_score": round(float(setup_score), 3),
        "market_trend": market_trend,
        "entry_confirmation": entry_ok,
        "risk_reward": rr,
        "invalidation": invalidation,
        "reasons": reasons,
    }

    return {
        **output,
        "classification": band["id"],
        "classification_label": band["label"],
        "should_trade": should_trade,
        "candle_entry": candle,
        "thresholds": dict(THRESHOLDS),
        "threshold_type": "initial_pending_backtest",
        "step": "5.3",
        "engine": "ai_trade_decision_v1",
        "rule": "classification_thresholds_pending_backtest",
        "note": band.get("note"),
        "schema_example_only": False,
        "output": output,  # clean contract payload
    }
