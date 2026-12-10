"""Phase 5 — Trade-worthiness ranking & coin selection.

Decides which scanned coins are worth trading (vs watch-only / idle WAIT).
Scan ≠ take trades; empty trade list on quiet days is valid.
"""

from __future__ import annotations

from typing import Any


MIN_TRADE_SCORE = 75.0  # Entry floor — place only when score ≥ 75
# Legacy hold floor kept for metrics/UI only — score-fade exit is DISABLED.
# Open positions hold to SL/TP; signal-end does not auto-close.
MIN_HOLD_SCORE = 75.0
MAX_TRADE_CANDIDATES = 3  # $300 paper capital — few concurrent ideas


def score_trade_worthiness(report: dict[str, Any]) -> dict[str, Any]:
    """Score one evaluated symbol for whether it should be traded."""
    decision = report.get("decision") or "WAIT"
    ai = report.get("ai_score") or report.get("scoring") or {}
    if isinstance(ai, dict) and ai.get("total") is not None:
        score = float(ai.get("total") or 0)
    else:
        score = float(report.get("score") or 0)
    cancelled = bool(report.get("signal_cancelled") or (report.get("data_quality") or {}).get("cancel_signal"))
    risk_class = report.get("risk_class") or "none"
    mtf = (report.get("multi_timeframe") or {}).get("classification") or {}
    alignment = mtf.get("alignment") or "unknown"
    confs = report.get("confirmations") or []
    conf_ok = sum(1 for c in confs if c.get("ok"))
    dq = report.get("data_quality") or (report.get("futures_intel") or {}).get("data_quality") or {}

    td = report.get("trade_decision") or {}
    classification = td.get("classification") or report.get("classification")
    # Accept id or human label (signal board sometimes surfaces the label)
    tradeable_classes = {
        "strong_setup_candidate",
        "qualified_setup",
        "Strong Setup Candidate",
        "Qualified Setup",
    }
    # Counter-trend allowed at reduced size (risk_size_mult) — not a hard block
    gates = {
        "side_long_or_short": decision in {"LONG", "SHORT"},
        "score_ok": score >= MIN_TRADE_SCORE,
        "not_cancelled": not cancelled,
        "data_quality_ok": not bool(dq.get("cancel_signal")),
        "multi_confirm_present": conf_ok >= 3,
        "classification_tradeable": (
            classification in tradeable_classes
            if classification
            else score >= MIN_TRADE_SCORE
        )
        or score >= MIN_TRADE_SCORE,
    }
    why: list[str] = []
    why_not: list[str] = []

    priority = score
    if alignment == "aligned_trend":
        priority += 8
        why.append("mtf_aligned_trend")
    elif alignment == "partial_align":
        priority += 3
        why.append("mtf_partial_align")
    elif alignment == "counter_trend":
        priority -= 12
        why_not.append("mtf_counter_trend")

    if risk_class == "standard":
        priority += 4
        why.append("risk_class_standard")
    elif risk_class == "reduced_size":
        priority -= 2
        why.append("risk_class_reduced_size")
    elif risk_class == "counter_trend_elevated":
        priority -= 8
        why.append("risk_class_counter_trend_reduced_size")

    if cancelled:
        why_not.append("signal_cancelled_data_quality")
    if decision == "WAIT":
        why_not.append("decision_wait")
    if score < MIN_TRADE_SCORE:
        why_not.append(f"score_below_{MIN_TRADE_SCORE}")
    if conf_ok < 3:
        why_not.append(f"confirmations_ok={conf_ok}<3")

    # Soft futures context
    special = report.get("special_signals") or {}
    primary = (special.get("primary") or {}).get("id")
    if decision == "LONG" and primary == "price_up_oi_up":
        priority += 2
        why.append("price_oi_trend_support")
    if decision == "SHORT" and primary == "price_down_oi_up":
        priority += 2
        why.append("price_oi_new_shorts")
    crowd = special.get("crowding_risks") or []
    if decision == "LONG" and "long_crowding" in crowd:
        priority -= 5
        why_not.append("long_crowding_risk")
    if decision == "SHORT" and "short_crowding" in crowd:
        priority -= 5
        why_not.append("short_crowding_risk")

    should_trade = all(gates.values())
    if should_trade:
        why.append(f"should_trade_{decision}")
    else:
        for g, ok in gates.items():
            if not ok:
                why_not.append(f"gate_fail:{g}")

    return {
        "should_trade": should_trade,
        "priority": round(priority, 3),
        "decision": decision,
        "score": score,
        "ai_score_total": score if isinstance(ai, dict) and ai.get("total") is not None else None,
        "risk_class": risk_class,
        "alignment": alignment,
        "gates": gates,
        "why": why,
        "why_not": why_not,
        "confirmations_ok": conf_ok,
        "min_trade_score": MIN_TRADE_SCORE,
    }


def select_trade_candidates(
    ranked_rows: list[dict[str, Any]],
    *,
    max_candidates: int = MAX_TRADE_CANDIDATES,
) -> dict[str, Any]:
    """From ranked scan rows, pick coins the bot should trade now."""
    candidates: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for row in ranked_rows:
        tw = row.get("trade_worthiness") or score_trade_worthiness(row)
        td = row.get("trade_decision") or {}
        item = {
            "symbol": row.get("symbol"),
            "decision": row.get("decision"),
            "score": row.get("score"),
            "setup_score": td.get("setup_score") or row.get("setup_score") or row.get("score"),
            "classification": td.get("classification") or row.get("classification"),
            "classification_label": td.get("classification_label")
            or row.get("classification_label"),
            "ai_score": row.get("ai_score") or row.get("scoring"),
            "trade_decision": td.get("output") or td or None,
            "priority": tw.get("priority"),
            "should_trade": tw.get("should_trade"),
            "risk_class": tw.get("risk_class") or row.get("risk_class"),
            "alignment": tw.get("alignment"),
            "why": tw.get("why") or [],
            "why_not": tw.get("why_not") or [],
            "gates": tw.get("gates") or {},
            "last_close": row.get("last_close"),
        }
        if tw.get("should_trade"):
            candidates.append(item)
        else:
            rejected.append(item)

    candidates.sort(key=lambda x: float(x.get("priority") or 0), reverse=True)
    selected = candidates[: max(0, max_candidates)]
    return {
        "step": "5.2",
        "engine": "ai_scanner_decision_v1",
        "trade_candidates": selected,
        "rejected_count": len(rejected),
        "candidate_count": len(selected),
        "max_candidates": max_candidates,
        "idle": len(selected) == 0,
        "rule": "scan_ne_take_trades_idle_days_valid",
        "scoring": "ai_scoring_model_v1_engineering_weights",
        "note": "এখানে Bot সিদ্ধান্ত নেয় কোন Coin-এ Trade করা উচিত — quiet day-এ খালি তালিকা বৈধ",
    }
