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
    ai = report.get("ai_score") or report.get("scoring") or {}
    setup_score = _f(ai.get("total") if isinstance(ai, dict) else None)
    if setup_score is None:
        setup_score = _f(report.get("score"), 0.0) or 0.0
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    aligned = mtf.get("alignment") in {"aligned_trend", "partial_align", "counter_trend"}
    # Liquidity touch-alone is a soft warning — do not veto qualified (≥75) setups
    # that already have multi-confirm + MTF context (user rule: score≥75 → signal).
    liq = report.get("liquidity") or (report.get("layers") or {}).get("liquidity") or {}
    if liq.get("touch_only_blocked") and setup_score < THRESHOLDS["qualified_setup_min"]:
        return False
    if liq.get("touch_only_blocked") and not aligned and conf_ok < 5:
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
    entry_ok = _entry_confirmation(report, decision)
    rr, invalidation = _estimate_rr_and_invalidation(
        report, decision, plan=plan, risk=risk
    )
    reasons = _build_reasons(report, decision, market_trend)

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
        "thresholds": dict(THRESHOLDS),
        "threshold_type": "initial_pending_backtest",
        "step": "5.3",
        "engine": "ai_trade_decision_v1",
        "rule": "classification_thresholds_pending_backtest",
        "note": band.get("note"),
        "schema_example_only": False,
        "output": output,  # clean contract payload
    }
