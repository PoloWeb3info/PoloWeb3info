"""Advanced Entry System — 6 gated steps before multi-entry.

1. Market Regime Detection (trending / ranging / reversal / high_volatility)
2. Liquidity Sweep Detection (sweep prior H/L then reclaim inside range)
3. Pullback Detection (temporary correction against the trend)
4. Candle-by-Candle Confirmation (15M + 5M closed only — no mid-candle guess)
5. Entry Quality Check (SL distance, fees, slippage, reward)
6. Trade Execution (all pass → multi-entry allowed; else WAIT)
"""

from __future__ import annotations

import time
from typing import Any

from ai_futures_pro.core.scheduler import INTERVAL_SECONDS

# Binance USDT-M taker fee ~0.04% per side (4 bps); round-trip ~8 bps.
DEFAULT_FEE_BPS_PER_SIDE = 4.0
DEFAULT_SLIPPAGE_BPS = 5.0
MIN_GROSS_RR = 2.0
MIN_NET_RR_AFTER_COSTS = 1.5  # after fees/spread/slippage drag
MAX_SL_ATR = 2.5
MIN_SL_ATR = 0.35


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _layers(report: dict[str, Any]) -> dict[str, Any]:
    return report.get("layers") if isinstance(report.get("layers"), dict) else {}


def detect_market_regime(report: dict[str, Any]) -> dict[str, Any]:
    """Classify market as trending, ranging, reversal, or high_volatility."""
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or (_layers(report).get("price_action") or {}).get("structure")
        or {}
    )
    tech = report.get("technical") or _layers(report).get("technical") or {}
    vola = report.get("volatility") or {}
    ind = tech.get("indicators") or tech
    atr = _f(ind.get("atr14")) or _f(vola.get("atr"))
    last = _f(report.get("last_close"))
    atr_pct = (atr / last * 100.0) if atr and last else None
    regime_raw = str(
        ms.get("regime")
        or ms.get("trend_state")
        or tech.get("volatility_regime")
        or vola.get("regime")
        or ""
    ).lower()
    bias = str(ms.get("bias") or "").lower()
    event = str(ms.get("event") or ms.get("structure_event") or "").upper()
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-6:]]

    # High volatility first
    vola_regime = str(vola.get("regime") or "").lower()
    if (
        regime_raw in {"high", "extreme", "shock", "high_volatility", "expansion"}
        or (atr_pct is not None and atr_pct >= 3.5)
        or (vola_regime == "expansion" and atr_pct is not None and atr_pct >= 2.5)
    ):
        regime = "high_volatility"
    elif regime_raw.startswith("continuation") or "trend" in regime_raw:
        regime = "trending"
    elif "CHOCH" in event and bias not in {"bullish", "bearish", "bull", "bear"}:
        regime = "reversal"
    elif "CHOCH" in event and ("HH" in labels[-3:] and "LL" in labels[-3:]):
        regime = "reversal"
    elif bias in {"bullish", "bearish", "bull", "bear"}:
        regime = "trending"
    elif (
        regime_raw in {"range", "ranging", "sideways", "compression"}
        or bias in {"range", "ranging", "sideways"}
        or (atr_pct is not None and atr_pct < 0.6)
    ):
        regime = "ranging"
    elif any(x in labels[-3:] for x in ("HH", "HL", "LH", "LL")):
        regime = "trending"
    else:
        regime = "ranging"

    # Trades allowed in trending (+ pullback) or reversal after sweep;
    # ranging / high_vol are wait-heavy unless quality is exceptional later.
    tradeable_regimes = {"trending", "reversal"}
    return {
        "ok": True,
        "regime": regime,
        "tradeable_regime": regime in tradeable_regimes,
        "bias": bias or None,
        "event": event or None,
        "atr_pct": round(atr_pct, 4) if atr_pct is not None else None,
        "raw": regime_raw or None,
        "step": 1,
        "name": "market_regime",
    }


def detect_liquidity_sweep(report: dict[str, Any], decision: str) -> dict[str, Any]:
    """Sweep prior high/low then close back inside range?"""
    liq = report.get("liquidity") or _layers(report).get("liquidity") or {}
    sweeps = list(liq.get("sweeps") or [])
    decision_u = (decision or "").upper()
    bull = [s for s in sweeps if s.get("side") == "bullish_sweep"]
    bear = [s for s in sweeps if s.get("side") == "bearish_sweep"]

    # Also accept structure labels that imply liquidity grab reclaim
    ms = (
        report.get("market_structure")
        or report.get("structure")
        or (_layers(report).get("price_action") or {}).get("structure")
        or {}
    )
    event = str(ms.get("event") or "").upper()

    matched = None
    reclaimed = False
    if decision_u == "LONG":
        if bull:
            matched = bull[-1]
            reclaimed = True
        elif "CHOCH" in event and "UP" in event and liq.get("entry_eligible"):
            matched = {"side": "bullish_sweep", "proxy": "choch_up_after_liquidity"}
            reclaimed = True
    elif decision_u == "SHORT":
        if bear:
            matched = bear[-1]
            reclaimed = True
        elif "CHOCH" in event and "DOWN" in event and liq.get("entry_eligible"):
            matched = {"side": "bearish_sweep", "proxy": "choch_down_after_liquidity"}
            reclaimed = True

    # Soft pass: entry_eligible after sweep engine already required reclaim
    if not reclaimed and bool(liq.get("entry_eligible")) and decision_u in {"LONG", "SHORT"}:
        reclaimed = True
        matched = matched or {"side": "structure_eligible", "proxy": "liquidity_entry_eligible"}

    ok = bool(reclaimed)
    return {
        "ok": ok,
        "reclaimed_inside_range": reclaimed,
        "sweep": matched,
        "sweeps_n": len(sweeps),
        "entry_eligible": bool(liq.get("entry_eligible")),
        "step": 2,
        "name": "liquidity_sweep",
        "reason": None if ok else "no_liquidity_sweep_reclaim",
    }


def detect_pullback(report: dict[str, Any], decision: str) -> dict[str, Any]:
    """Temporary correction against the trend (not chase)."""
    decision_u = (decision or "").upper()
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    gates = mtf.get("gates") or {}
    h1_setup = str(gates.get("setup_1h") or "")
    narrative = mtf.get("narrative") or []
    pullback_flag = h1_setup == "pullback" or any(
        "Pullback" in str(x) for x in narrative
    )

    ms = (
        report.get("market_structure")
        or report.get("structure")
        or (_layers(report).get("price_action") or {}).get("structure")
        or {}
    )
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-4:]]
    beh = report.get("candle_behavior") or _layers(report).get("candle_behavior") or {}
    loc = beh.get("location") or {}
    zone = str(loc.get("zone") or (report.get("pattern_context") or {}).get("zone") or "").lower()

    structure_pb = False
    if decision_u == "LONG":
        structure_pb = "HL" in labels[-3:] or zone in {"demand", "compressed"} or bool(
            loc.get("near_demand")
        )
    elif decision_u == "SHORT":
        structure_pb = "LH" in labels[-3:] or zone in {"supply", "compressed"} or bool(
            loc.get("near_supply")
        )

    # Candle entry already encodes pullback gates — reuse soft signal
    candle = report.get("_candle_entry") or {}
    candle_pb = bool((candle.get("gates") or {}).get("pullback_zone"))

    ok = bool(pullback_flag or structure_pb or candle_pb)
    return {
        "ok": ok,
        "pullback_flag": pullback_flag,
        "structure_pullback": structure_pb,
        "zone": zone or None,
        "labels": labels,
        "step": 3,
        "name": "pullback",
        "reason": None if ok else "no_pullback_correction",
    }


def _bar_closed(open_time_ms: int | None, timeframe: str, *, now_ms: int | None = None) -> bool:
    if open_time_ms is None:
        return False
    period_ms = INTERVAL_SECONDS.get(timeframe, 900) * 1000
    now = now_ms if now_ms is not None else int(time.time() * 1000)
    return int(open_time_ms) + period_ms <= now


def candle_close_confirmation(
    report: dict[str, Any],
    *,
    primary_tf: str = "15m",
    entry_tf: str = "5m",
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Require 15M and 5M candle closes — never enter on a forming bar guess."""
    frames = (report.get("multi_timeframe") or {}).get("frames") or {}
    # Accept several key styles
    def _frame(tf: str) -> dict[str, Any]:
        for k, v in frames.items():
            if str(k).lower().replace(" ", "") == tf.lower().replace(" ", ""):
                return v if isinstance(v, dict) else {}
        aliases = {
            "15m": ["15m", "15M", "m15", "M15"],
            "5m": ["5m", "5M", "m5", "M5"],
        }
        for a in aliases.get(tf, [tf]):
            if a in frames and isinstance(frames[a], dict):
                return frames[a]
        return {}

    f15 = _frame(primary_tf)
    f5 = _frame(entry_tf)

    # Explicit closed flags from series / report
    c15 = report.get("primary_candle_closed")
    c5 = report.get("entry_candle_closed")
    if c15 is None:
        c15 = f15.get("closed")
    if c5 is None:
        c5 = f5.get("closed")

    ot15 = _f(f15.get("open_time") or f15.get("open_time_ms") or report.get("primary_open_time"))
    ot5 = _f(f5.get("open_time") or f5.get("open_time_ms") or report.get("entry_open_time"))

    closed_15 = bool(c15) if c15 is not None else (
        _bar_closed(int(ot15), primary_tf, now_ms=now_ms) if ot15 is not None else None
    )
    closed_5 = bool(c5) if c5 is not None else (
        _bar_closed(int(ot5), entry_tf, now_ms=now_ms) if ot5 is not None else None
    )

    # Fallback: engine already analyzes closed bars — if report says forming=False
    if closed_15 is None and report.get("analysis_on_closed_bars") is True:
        closed_15 = True
    if closed_5 is None and report.get("analysis_on_closed_bars") is True:
        closed_5 = True

    # Last resort: if we cannot prove open, require explicit closed flags → fail closed
    if closed_15 is None:
        closed_15 = False
    if closed_5 is None:
        closed_5 = False

    ok = bool(closed_15 and closed_5)
    return {
        "ok": ok,
        "primary_tf": primary_tf,
        "entry_tf": entry_tf,
        "primary_closed": bool(closed_15),
        "entry_closed": bool(closed_5),
        "step": 4,
        "name": "candle_close_confirmation",
        "reason": None
        if ok
        else "wait_15m_5m_candle_close",
        "rule": "no_mid_candle_entry_guess",
    }


def entry_quality_check(
    report: dict[str, Any],
    decision: str,
    *,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
    spread_bps: float | None = None,
    slippage_bps: float | None = None,
    fee_bps_per_side: float = DEFAULT_FEE_BPS_PER_SIDE,
) -> dict[str, Any]:
    """SL distance, fees, slippage, and net reward vs risk."""
    decision_u = (decision or "").upper()
    last = _f(report.get("last_close"))
    plan = plan or {}
    risk = risk or {}
    sl = _f(plan.get("stop_loss") or report.get("invalidation"))
    tps = plan.get("take_profits") or []
    tp1 = _f((tps[0] or {}).get("price")) if tps else None
    if tp1 is None:
        tp1 = _f(risk.get("tp1") or report.get("tp1"))

    tech = report.get("technical") or _layers(report).get("technical") or {}
    ind = tech.get("indicators") or tech
    atr = _f(ind.get("atr14")) or _f((report.get("volatility") or {}).get("atr"))
    if atr is None and last:
        atr = last * 0.01

    liq = report.get("liquidity") or _layers(report).get("liquidity") or {}
    book = liq.get("book") or {}
    fi = report.get("futures_intel") or report.get("futures_intelligence") or {}
    if isinstance(fi, dict):
        book = book or fi.get("order_book") or fi.get("book") or {}
    if spread_bps is None:
        spread_bps = _f(book.get("spread_bps") or liq.get("spread_bps") or report.get("spread_bps"))
    if slippage_bps is None:
        slippage_bps = _f(
            report.get("expected_slippage_bps")
            or (report.get("risk_control_center") or {}).get("maximum_slippage_bps")
        )
        if slippage_bps is None:
            slippage_bps = DEFAULT_SLIPPAGE_BPS

    sl_dist = abs(last - sl) if last is not None and sl is not None else None
    sl_atr = (sl_dist / atr) if sl_dist is not None and atr and atr > 0 else None

    # Upgrade 3 — Dynamic RR Engine is the Net RR authority
    from ai_futures_pro.engine.dynamic_rr import run_dynamic_rr_engine

    drr = None
    if last is not None and sl is not None and decision_u in {"LONG", "SHORT"}:
        drr = run_dynamic_rr_engine(
            side=decision_u,
            entry=float(last),
            stop=float(sl),
            take_profits=list(tps)
            if tps
            else (
                [{"label": "TP1", "price": tp1, "close_pct": 100.0}]
                if tp1 is not None
                else []
            ),
            report=report,
            atr=atr,
            fee_bps_per_side=fee_bps_per_side,
            slippage_bps=slippage_bps,
            spread_bps=spread_bps,
            adjust_tp_to_meet_net=False,
        )
    gross_rr = _f((drr or {}).get("gross_rr"))
    net_rr = _f((drr or {}).get("net_rr"))
    if gross_rr is None and last is not None and sl is not None and tp1 is not None and sl_dist:
        gross_rr = abs(tp1 - last) / sl_dist
    fee_rt_bps = float(fee_bps_per_side) * 2.0
    cost_bps = (
        (drr or {}).get("costs", {}).get("total_cost_bps")
        if isinstance(drr, dict)
        else None
    )
    if cost_bps is None:
        cost_bps = fee_rt_bps + float(spread_bps or 0.0) + float(slippage_bps or 0.0)
    cost_rr_drag = (
        (drr or {}).get("costs", {}).get("cost_rr_drag")
        if isinstance(drr, dict)
        else None
    )
    if cost_rr_drag is None and last and sl_dist and sl_dist > 0:
        cost_rr_drag = (last * (float(cost_bps) / 10_000.0)) / sl_dist
        if net_rr is None and gross_rr is not None:
            net_rr = gross_rr - cost_rr_drag

    problems: list[str] = []
    if decision_u not in {"LONG", "SHORT"}:
        problems.append("no_side")
    if sl_dist is None or sl_dist <= 0:
        problems.append("missing_stop_distance")
    if sl_atr is not None and sl_atr > MAX_SL_ATR:
        problems.append("stop_too_wide")
    if sl_atr is not None and sl_atr < MIN_SL_ATR:
        problems.append("stop_too_tight")
    if gross_rr is None or gross_rr < MIN_GROSS_RR:
        problems.append("rr_below_1_to_2")
    if net_rr is not None and net_rr < MIN_NET_RR_AFTER_COSTS:
        problems.append("net_rr_after_costs_too_low")
    if spread_bps is not None and spread_bps > 12.0:
        problems.append("spread_too_wide")
    if isinstance(drr, dict) and drr.get("primary") == "tp_not_liquidity_executable":
        problems.append("tp_not_liquidity_executable")

    ok = not problems
    return {
        "ok": ok,
        "entry": last,
        "stop_loss": sl,
        "tp1": tp1,
        "sl_distance": round(sl_dist, 8) if sl_dist is not None else None,
        "sl_atr": round(sl_atr, 4) if sl_atr is not None else None,
        "gross_rr": round(gross_rr, 4) if gross_rr is not None else None,
        "net_rr": round(net_rr, 4) if net_rr is not None else None,
        "fee_bps_round_trip": fee_rt_bps,
        "spread_bps": spread_bps,
        "slippage_bps": slippage_bps,
        "cost_bps": round(float(cost_bps), 3) if cost_bps is not None else None,
        "cost_rr_drag": round(cost_rr_drag, 4) if cost_rr_drag is not None else None,
        "dynamic_rr": drr,
        "problems": problems,
        "step": 5,
        "name": "entry_quality",
        "reason": None if ok else (problems[0] if problems else "entry_quality_fail"),
        "rule": "gate_on_net_rr_not_gross_atr_multiple_alone",
    }


def run_advanced_entry(
    report: dict[str, Any] | None = None,
    *,
    decision: str | None = None,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
    primary_tf: str = "15m",
    entry_tf: str = "5m",
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Run all 6 steps. Execution allowed only when every required gate passes."""
    report = dict(report or {})
    decision_u = (decision or report.get("decision") or "WAIT").upper()
    if decision_u not in {"LONG", "SHORT", "WAIT"}:
        decision_u = "WAIT"

    regime = detect_market_regime(report)
    sweep = detect_liquidity_sweep(report, decision_u)
    pullback = detect_pullback(report, decision_u)
    candles = candle_close_confirmation(
        report, primary_tf=primary_tf, entry_tf=entry_tf, now_ms=now_ms
    )
    # Quality needs a plan; defer until SL/TP are available (orchestrator rebuild)
    if plan is None and risk is None:
        quality = {
            "ok": True,
            "deferred": True,
            "step": 5,
            "name": "entry_quality",
            "reason": None,
            "note": "deferred_until_plan",
        }
    else:
        quality = entry_quality_check(
            report, decision_u, plan=plan, risk=risk
        )

    # Regime gate: ranging / high_vol → WAIT unless reversal+sweep already strong
    regime_ok = bool(regime.get("tradeable_regime"))
    if regime.get("regime") == "ranging":
        regime_ok = False
    if regime.get("regime") == "high_volatility":
        # Only allow if sweep+pullback+quality all already look strong
        regime_ok = bool(sweep.get("ok") and pullback.get("ok") and quality.get("ok"))

    if decision_u == "WAIT":
        steps_ok = False
        exec_ok = False
        reason = "decision_wait"
    else:
        gates = {
            "regime": regime_ok,
            "liquidity_sweep": bool(sweep.get("ok")),
            "pullback": bool(pullback.get("ok")),
            "candle_closes": bool(candles.get("ok")),
            "entry_quality": bool(quality.get("ok")),
        }
        steps_ok = all(gates.values())
        # Execution (multi-entry) only when plan exists and all gates pass
        exec_ok = bool(steps_ok and plan is not None)
        reason = None
        if not steps_ok:
            for k, v in gates.items():
                if not v:
                    reason = f"advanced_entry_fail_{k}"
                    break
        elif plan is None:
            reason = "advanced_entry_wait_plan"
            exec_ok = False

    execution = {
        "ok": bool(exec_ok),
        "action": "multi_entry" if exec_ok else "WAIT",
        "step": 6,
        "name": "trade_execution",
        "rule": "all_filters_pass_then_multi_entry_else_wait",
        "reason": reason,
    }

    return {
        "ok": bool(exec_ok),
        "decision": decision_u if exec_ok else "WAIT",
        "side_bias": decision_u if decision_u in {"LONG", "SHORT"} else None,
        "engine": "advanced_entry_system_v1",
        "steps": {
            "1_market_regime": regime,
            "2_liquidity_sweep": sweep,
            "3_pullback": pullback,
            "4_candle_closes": candles,
            "5_entry_quality": quality,
            "6_execution": execution,
        },
        "gates": {
            "regime": regime_ok if decision_u in {"LONG", "SHORT"} else False,
            "liquidity_sweep": bool(sweep.get("ok")) if decision_u in {"LONG", "SHORT"} else False,
            "pullback": bool(pullback.get("ok")) if decision_u in {"LONG", "SHORT"} else False,
            "candle_closes": bool(candles.get("ok")),
            "entry_quality": bool(quality.get("ok")) if decision_u in {"LONG", "SHORT"} else False,
            "execution": bool(exec_ok),
        },
        "failed_step": reason,
        "note": "Mid-candle estimates never trigger entry; multi-entry only after all gates",
    }
