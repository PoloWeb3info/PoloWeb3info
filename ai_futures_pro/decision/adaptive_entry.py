"""Adaptive Entry Engine — strategy-family-specific gates (Upgrade 1).

Three families (not one shared gate stack):
  1. Trend Pullback     → Trend + Pullback + Confirmation
  2. Liquidity Reversal → Sweep + Reclaim + Reversal Confirmation
  3. Range Trading      → Range boundary + Rejection + Confirmation

Liquidity Sweep is NOT mandatory for every family.
But a strategy that enters WITHOUT a sweep cannot go Live until its own
Historical Backtest + Paper Validation is complete.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.decision.advanced_entry import (
    candle_close_confirmation,
    detect_liquidity_sweep,
    detect_market_regime,
    detect_pullback,
    entry_quality_check,
)


ENGINE_NAME = "adaptive_entry_engine_v1"

FAMILY_TREND_PULLBACK = "trend_pullback"
FAMILY_LIQUIDITY_REVERSAL = "liquidity_reversal"
FAMILY_RANGE_TRADING = "range_trading"

# Per-family entry rules + default SL/TP ATR multiples (own plan profile)
FAMILY_PROFILES: dict[str, dict[str, Any]] = {
    FAMILY_TREND_PULLBACK: {
        "id": FAMILY_TREND_PULLBACK,
        "label": "Trend Pullback",
        "strategy_id": "trend_pullback",
        "entry_condition": "Trend + Pullback + Confirmation",
        "required_gates": ("trend", "pullback", "confirmation"),
        "sweep_required": False,
        "sl_atr": 1.0,
        "tp1_atr": 2.0,
        "tp_step_atr": 1.0,
        "min_rr": 2.0,
        "note": "Continuation only after pullback — sweep optional",
    },
    FAMILY_LIQUIDITY_REVERSAL: {
        "id": FAMILY_LIQUIDITY_REVERSAL,
        "label": "Liquidity Reversal",
        "strategy_id": "liquidity_reversal",
        "entry_condition": "Sweep + Reclaim + Reversal Confirmation",
        "required_gates": ("sweep", "reclaim", "reversal_confirmation"),
        "sweep_required": True,
        "sl_atr": 1.2,
        "tp1_atr": 2.5,
        "tp_step_atr": 1.0,
        "min_rr": 2.0,
        "note": "Sweep reclaim is the edge — mandatory for this family",
    },
    FAMILY_RANGE_TRADING: {
        "id": FAMILY_RANGE_TRADING,
        "label": "Range Trading",
        "strategy_id": "range_trading",
        "entry_condition": "Range boundary + Rejection + Confirmation",
        "required_gates": ("range_boundary", "rejection", "confirmation"),
        "sweep_required": False,
        "sl_atr": 0.8,
        "tp1_atr": 1.5,
        "tp_step_atr": 0.75,
        "min_rr": 1.8,
        "note": "Fade range extremes — sweep optional; validated before live",
    },
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _candle_gates(report: dict[str, Any], decision: str) -> dict[str, Any]:
    candle = report.get("_candle_entry") or report.get("candle_entry") or {}
    if not isinstance(candle, dict):
        candle = {}
    gates = candle.get("gates") if isinstance(candle.get("gates"), dict) else {}
    return {
        "ok": bool(candle.get("ok")),
        "confirm": candle.get("confirm"),
        "reason": candle.get("reason"),
        "pullback_zone": bool(gates.get("pullback_zone")),
        "pressure_fade": bool(gates.get("pressure_fade")) if "pressure_fade" in gates else True,
        "candle_confirm": bool(gates.get("candle_confirm") or candle.get("ok")),
        "raw": candle,
    }


def _range_boundary(report: dict[str, Any], decision: str) -> dict[str, Any]:
    """Detect price at range high/low with rejection."""
    ms = report.get("market_structure") or report.get("structure") or {}
    zone = str(ms.get("zone") or report.get("zone") or "").lower()
    decision_u = (decision or "").upper()
    candle = _candle_gates(report, decision_u)
    confirm = str(candle.get("confirm") or "").lower()

    at_high = zone in {"supply", "resistance", "range_high", "high"}
    at_low = zone in {"demand", "support", "range_low", "low"}
    # Also accept structure labels
    labels = [str(x).upper() for x in (ms.get("labels") or [])[-4:]]
    if "HH" in labels or "LH" in labels:
        at_high = at_high or decision_u == "SHORT"
    if "LL" in labels or "HL" in labels:
        at_low = at_low or decision_u == "LONG"

    rejection = any(
        tok in confirm
        for tok in ("rejection", "pin", "hammer", "shooting", "engulf", "choch")
    ) or bool(candle.get("ok"))

    boundary_ok = (decision_u == "LONG" and at_low) or (decision_u == "SHORT" and at_high)
    return {
        "ok": bool(boundary_ok),
        "at_high": at_high,
        "at_low": at_low,
        "zone": zone or None,
        "rejection": rejection,
        "reason": None if boundary_ok else "not_at_range_boundary_for_side",
    }


def select_family(
    report: dict[str, Any],
    decision: str,
    *,
    regime: dict[str, Any] | None = None,
    sweep: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Pick the best strategy family for this setup."""
    decision_u = (decision or "").upper()
    regime = regime or detect_market_regime(report)
    sweep = sweep or detect_liquidity_sweep(report, decision_u)
    rname = str(regime.get("regime") or "").lower()
    # Honour explicit structure/regime tags (detector may map bias→trending)
    ms = report.get("market_structure") or report.get("structure") or {}
    explicit = str(ms.get("regime") or ms.get("trend_state") or "").lower()
    if explicit in {"reversal", "ranging", "trending", "high_volatility"}:
        rname = explicit

    # Explicit priority: sweep+reversal regime → liquidity reversal
    if rname == "reversal" or (sweep.get("ok") and rname != "trending"):
        if sweep.get("ok") or rname == "reversal":
            fam = FAMILY_LIQUIDITY_REVERSAL
            why = "regime_reversal_or_sweep" if rname == "reversal" else "sweep_context"
            return {"family": fam, "why": why, "regime": rname, "sweep_ok": bool(sweep.get("ok"))}

    if rname == "ranging":
        return {
            "family": FAMILY_RANGE_TRADING,
            "why": "regime_ranging",
            "regime": rname,
            "sweep_ok": bool(sweep.get("ok")),
        }

    if rname == "high_volatility":
        # Prefer reversal-with-sweep; else no family (WAIT)
        if sweep.get("ok"):
            return {
                "family": FAMILY_LIQUIDITY_REVERSAL,
                "why": "high_vol_with_sweep",
                "regime": rname,
                "sweep_ok": True,
            }
        return {
            "family": None,
            "why": "high_volatility_without_sweep",
            "regime": rname,
            "sweep_ok": False,
        }

    # Default trending → trend pullback (sweep NOT required)
    return {
        "family": FAMILY_TREND_PULLBACK,
        "why": "regime_trending_pullback",
        "regime": rname or "trending",
        "sweep_ok": bool(sweep.get("ok")),
    }


def evaluate_family_gates(
    family: str,
    report: dict[str, Any],
    decision: str,
    *,
    regime: dict[str, Any],
    sweep: dict[str, Any],
    pullback: dict[str, Any],
    candles: dict[str, Any],
) -> dict[str, Any]:
    """Apply only this family's required gates."""
    profile = FAMILY_PROFILES[family]
    decision_u = (decision or "").upper()
    candle = _candle_gates(report, decision_u)
    gates: dict[str, bool] = {}
    details: dict[str, Any] = {}

    if family == FAMILY_TREND_PULLBACK:
        trend_ok = str(regime.get("regime") or "") == "trending" or bool(
            regime.get("bias")
        )
        # Allow trending bias even if regime labeled continuation
        if str(regime.get("regime")) in {"trending", "reversal"}:
            # reversal should not use this family — but if selected, require trend-like bias
            trend_ok = str(regime.get("regime")) == "trending"
        pullback_ok = bool(pullback.get("ok") or candle.get("pullback_zone"))
        confirm_ok = bool(
            candle.get("candle_confirm") and candle.get("pressure_fade") and candles.get("ok")
        )
        gates = {
            "trend": trend_ok,
            "pullback": pullback_ok,
            "confirmation": confirm_ok,
        }
        details = {
            "trend": {"ok": trend_ok, "regime": regime.get("regime")},
            "pullback": {"ok": pullback_ok, "advanced": pullback.get("ok"), "candle_zone": candle.get("pullback_zone")},
            "confirmation": {
                "ok": confirm_ok,
                "candle": candle.get("confirm"),
                "closed_bars": candles.get("ok"),
            },
            "liquidity_sweep_optional": {
                "ok": bool(sweep.get("ok")),
                "required": False,
                "note": "Sweep optional for Trend Pullback",
            },
        }

    elif family == FAMILY_LIQUIDITY_REVERSAL:
        sweep_ok = bool(sweep.get("ok"))
        reclaim = bool(sweep.get("ok"))  # detect_liquidity_sweep already requires reclaim
        # Reversal confirmation: candle confirm or CHOCH against prior trend
        rev_confirm = bool(
            candle.get("candle_confirm")
            or candle.get("ok")
            or str(candle.get("confirm") or "").upper().startswith("CHOCH")
        ) and bool(candles.get("ok"))
        gates = {
            "sweep": sweep_ok,
            "reclaim": reclaim,
            "reversal_confirmation": rev_confirm,
        }
        details = {
            "sweep": sweep,
            "reclaim": {"ok": reclaim, "tied_to_sweep_engine": True},
            "reversal_confirmation": {
                "ok": rev_confirm,
                "candle": candle.get("confirm"),
                "closed_bars": candles.get("ok"),
            },
            "liquidity_sweep_optional": {
                "ok": sweep_ok,
                "required": True,
                "note": "Sweep mandatory for Liquidity Reversal",
            },
        }

    else:  # RANGE_TRADING
        boundary = _range_boundary(report, decision_u)
        rejection = bool(boundary.get("rejection") or candle.get("ok"))
        confirm_ok = bool(candle.get("candle_confirm") or candle.get("ok")) and bool(
            candles.get("ok")
        )
        gates = {
            "range_boundary": bool(boundary.get("ok")),
            "rejection": rejection,
            "confirmation": confirm_ok,
        }
        details = {
            "range_boundary": boundary,
            "rejection": {"ok": rejection, "confirm": candle.get("confirm")},
            "confirmation": {
                "ok": confirm_ok,
                "closed_bars": candles.get("ok"),
            },
            "liquidity_sweep_optional": {
                "ok": bool(sweep.get("ok")),
                "required": False,
                "note": "Sweep optional for Range Trading",
            },
        }

    failed = [k for k, v in gates.items() if not v]
    return {
        "ok": len(failed) == 0 and decision_u in {"LONG", "SHORT"},
        "gates": gates,
        "failed_gates": failed,
        "details": details,
        "profile": profile,
    }


def run_adaptive_entry(
    report: dict[str, Any] | None = None,
    *,
    decision: str | None = None,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
    primary_tf: str = "15m",
    entry_tf: str = "5m",
    now_ms: int | None = None,
    strategy_validation: dict[str, Any] | None = None,
    live_mode: bool = False,
    paper_mode: bool = True,
) -> dict[str, Any]:
    """Adaptive Entry Engine — family-specific gates + live sweep-less rule."""
    rep = dict(report or {})
    decision_u = (decision or rep.get("decision") or "WAIT").upper()
    if decision_u not in {"LONG", "SHORT", "WAIT"}:
        decision_u = "WAIT"

    regime = detect_market_regime(rep)
    sweep = detect_liquidity_sweep(rep, decision_u if decision_u != "WAIT" else "LONG")
    pullback = (
        detect_pullback(rep, decision_u)
        if decision_u in {"LONG", "SHORT"}
        else {"ok": False, "reason": "no_side"}
    )
    candles = candle_close_confirmation(
        rep, primary_tf=primary_tf, entry_tf=entry_tf, now_ms=now_ms
    )
    if plan is None and risk is None:
        quality = {
            "ok": True,
            "deferred": True,
            "name": "entry_quality",
            "note": "deferred_until_plan",
        }
    else:
        quality = entry_quality_check(
            rep, decision_u if decision_u != "WAIT" else "WAIT", plan=plan, risk=risk
        )

    selected = select_family(rep, decision_u, regime=regime, sweep=sweep)
    family = selected.get("family")

    if decision_u == "WAIT" or not family:
        return {
            "ok": False,
            "engine": ENGINE_NAME,
            "decision": "WAIT",
            "family": family,
            "family_selection": selected,
            "uses_sweep": False,
            "sweep_present": bool(sweep.get("ok")),
            "failed_step": selected.get("why") or "decision_wait",
            "gates": {},
            "sl_tp_profile": None,
            "live_blocked_sweep_less_unvalidated": False,
            "promotion_rule": (
                "sweep_less_strategies_need_backtest_and_paper_before_live"
            ),
            "note": "Adaptive Entry — no matching strategy family",
            "fills_invented": False,
        }

    family_eval = evaluate_family_gates(
        family,
        rep,
        decision_u,
        regime=regime,
        sweep=sweep,
        pullback=pullback,
        candles=candles,
    )
    profile = FAMILY_PROFILES[family]
    uses_sweep = bool(profile["sweep_required"])
    sweep_present = bool(sweep.get("ok"))

    # Quality still required when plan exists
    quality_ok = bool(quality.get("ok"))
    steps_ok = bool(family_eval.get("ok") and quality_ok)
    exec_ok = bool(steps_ok and plan is not None)

    # Live rule: without sweep → must be validated (backtest + paper)
    live_block = False
    live_block_reason = None
    if live_mode and exec_ok and not sweep_present:
        sid = profile["strategy_id"]
        row = (strategy_validation or {}).get(sid) or {}
        stage = str(row.get("validation_stage") or "pending_backtest")
        live_ok = bool(row.get("live_eligible")) and stage == "live_eligible"
        if not live_ok:
            live_block = True
            live_block_reason = "sweep_less_strategy_needs_backtest_and_paper_before_live"
            exec_ok = False

    failed_step = None
    if not family_eval.get("ok"):
        failed = family_eval.get("failed_gates") or []
        failed_step = f"adaptive_fail_{failed[0]}" if failed else "adaptive_family_gates"
    elif not quality_ok and not quality.get("deferred"):
        failed_step = "adaptive_fail_entry_quality"
    elif plan is None and steps_ok:
        failed_step = "adaptive_wait_plan"
        exec_ok = False
    elif live_block:
        failed_step = live_block_reason

    sl_tp_profile = {
        "family": family,
        "sl_atr": profile["sl_atr"],
        "tp1_atr": profile["tp1_atr"],
        "tp_step_atr": profile["tp_step_atr"],
        "min_rr": profile["min_rr"],
        "strategy_id": profile["strategy_id"],
    }

    return {
        "ok": bool(exec_ok),
        "engine": ENGINE_NAME,
        "decision": decision_u if exec_ok else "WAIT",
        "side_bias": decision_u if decision_u in {"LONG", "SHORT"} else None,
        "family": family,
        "family_label": profile["label"],
        "entry_condition": profile["entry_condition"],
        "family_selection": selected,
        "family_gates": family_eval.get("gates"),
        "family_details": family_eval.get("details"),
        "failed_gates": family_eval.get("failed_gates"),
        "failed_step": failed_step,
        "uses_sweep": uses_sweep,
        "sweep_present": sweep_present,
        "sweep_required_for_family": bool(profile["sweep_required"]),
        "sl_tp_profile": sl_tp_profile,
        "shared_components": {
            "regime": regime,
            "liquidity_sweep": sweep,
            "pullback": pullback,
            "candle_closes": candles,
            "entry_quality": quality,
        },
        "gates": {
            **(family_eval.get("gates") or {}),
            "entry_quality": quality_ok if decision_u in {"LONG", "SHORT"} else False,
            "execution": bool(exec_ok),
        },
        "live_mode": bool(live_mode),
        "paper_mode": bool(paper_mode),
        "live_blocked_sweep_less_unvalidated": live_block,
        "promotion_rule": "sweep_less_strategies_need_backtest_and_paper_before_live",
        "rule": "adaptive_family_gates_not_one_size_fits_all",
        "note": (
            "Adaptive Entry Engine — each strategy family has own entry/SL/TP; "
            "sweep not mandatory for all; sweep-less live needs own validation"
        ),
        "fills_invented": False,
        "profitability_promised": False,
    }
