"""Trade Outcome Learning — post-trade review for every closed trade.

After each close the engine answers:

1. Was entry late?
2. Was the liquidity sweep wrong?
3. Was pullback confirmation weak?
4. Was stop-loss too tight?
5. Was HTF trend wrong / conflicted?
6. Was Funding / OI contrary?
7. Should TP have been taken earlier?
8. Which strategy is losing the most?

Hard rule: losses MUST NOT auto-change strategy or lower thresholds.
Any proposed change requires a new version that passes Backtest + Paper first.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.performance.loss_analysis import (
    LOSS_FACTOR_IDS,
    LOSS_FACTOR_LABELS,
    _factor_futures_contrary,
    _factor_htf_conflict,
    _factor_late_entry,
    _factor_stop_too_tight,
    _factor_wrong_sweep,
    _snap,
    analyze_losing_trade,
    strategy_performance_analysis,
)
from ai_futures_pro.performance.metrics import strategy_breakdown

OUTCOME_QUESTION_IDS = (
    "late_entry",
    "wrong_liquidity_sweep",
    "weak_pullback_confirmation",
    "stop_too_tight",
    "htf_conflict",
    "futures_contrary",
    "early_tp_missed",
)

OUTCOME_QUESTION_LABELS = {
    "late_entry": "Entry was late",
    "wrong_liquidity_sweep": "Liquidity sweep was wrong",
    "weak_pullback_confirmation": "Pullback confirmation was weak",
    "stop_too_tight": "Stop-loss was too tight",
    "htf_conflict": "HTF trend was wrong / conflicted",
    "futures_contrary": "Funding / OI was contrary",
    "early_tp_missed": "TP should have been taken earlier",
}

OUTCOME_QUESTIONS_BN = {
    "late_entry": "Entry Late ছিল?",
    "wrong_liquidity_sweep": "Liquidity Sweep ভুল ছিল?",
    "weak_pullback_confirmation": "Pullback Confirmation দুর্বল ছিল?",
    "stop_too_tight": "Stop Loss খুব কাছাকাছি ছিল?",
    "htf_conflict": "HTF Trend ভুল ছিল?",
    "futures_contrary": "Funding/OI বিপরীত ছিল?",
    "early_tp_missed": "TP আগে নেওয়া উচিত ছিল?",
}

# Learning never mutates live strategy / thresholds automatically.
AUTO_MUTATION_FORBIDDEN = True
MUTATION_RULE = "new_versions_require_backtest_and_paper_first"


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _factor_weak_pullback(trade: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    entry_reason = str(trade.get("entry_reason") or snap.get("entry_reason") or "").lower()
    candle = snap.get("candle_entry_quality") or {}
    gates = (candle.get("gates") if isinstance(candle, dict) else None) or {}
    adv = snap.get("advanced_entry") or {}
    adv_gates = (adv.get("gates") if isinstance(adv, dict) else None) or {}
    adaptive = snap.get("adaptive_entry") or {}
    family = str(
        adaptive.get("family")
        or (snap.get("market_regime") or {}).get("family")
        or ""
    ).lower()

    weak_tokens = (
        "no_pullback",
        "weak_pullback",
        "soft_pullback",
        "pullback_fail",
        "impulse_entry",
        "momentum_chase",
        "hh_chase",
        "no_pullback_confirm",
    )
    # Ignore strategy-catalog tokens embedded in entry_reason (e.g. strategies=momentum)
    reason_core = entry_reason.split("strategies=")[0]
    if any(tok in reason_core for tok in weak_tokens):
        reasons.append("entry_reason_weak_or_missing_pullback")

    if gates.get("pullback_zone") is False:
        reasons.append("candle_pullback_zone_failed")
    if gates.get("candle_confirm") is False and gates.get("pullback_zone") is not True:
        reasons.append("candle_confirm_weak_without_pullback")
    if adv_gates.get("pullback") is False:
        reasons.append("advanced_pullback_not_confirmed")

    steps = (adv.get("steps") if isinstance(adv, dict) else None) or {}
    pb = steps.get("1_pullback") or steps.get("pullback") or {}
    if isinstance(pb, dict):
        if pb.get("ok") is False or pb.get("weak") or pb.get("soft"):
            reasons.append("advanced_step_pullback_weak")
        if pb.get("confirmation") in {False, "weak", "none", "soft"}:
            reasons.append(f"pullback_confirmation_{pb.get('confirmation')}")

    # Trend-pullback family without a hard pullback confirm is a direct miss
    if "pullback" in family or family == "trend_pullback":
        if adv_gates.get("pullback") is not True and gates.get("pullback_zone") is not True:
            reasons.append("trend_pullback_family_without_confirm")

    late = snap.get("late_entry") or {}
    if isinstance(late, dict) and (late.get("missed_entry") or {}).get("fomo_blocked"):
        # FOMO path implies no real pullback wait
        reasons.append("fomo_path_skipped_pullback_wait")

    flagged = bool(reasons)
    return {
        "id": "weak_pullback_confirmation",
        "question": OUTCOME_QUESTIONS_BN["weak_pullback_confirmation"],
        "flagged": flagged,
        "confidence": "high" if len(reasons) >= 2 else ("medium" if flagged else "low"),
        "evidence": reasons,
        "label": OUTCOME_QUESTION_LABELS["weak_pullback_confirmation"],
    }


def _tp_levels(trade: dict[str, Any], snap: dict[str, Any]) -> list[float]:
    levels: list[float] = []
    sl_tp = trade.get("sl_tp_levels") or {}
    for key in ("take_profit", "tp1", "tp"):
        px = _f(sl_tp.get(key))
        if px > 0:
            levels.append(px)
    for tp in list(sl_tp.get("take_profits") or []):
        if isinstance(tp, dict):
            px = _f(tp.get("price"))
            if px > 0:
                levels.append(px)
    plan = snap.get("plan") or snap.get("trade_plan") or {}
    for tp in list(plan.get("take_profits") or []):
        if isinstance(tp, dict):
            px = _f(tp.get("price"))
            if px > 0:
                levels.append(px)
    drr = snap.get("dynamic_rr") or {}
    for tp in list(drr.get("take_profits") or []):
        if isinstance(tp, dict):
            px = _f(tp.get("price"))
            if px > 0:
                levels.append(px)
    # unique preserve order
    out: list[float] = []
    seen: set[float] = set()
    for px in levels:
        if px not in seen:
            seen.add(px)
            out.append(px)
    return out


def _factor_early_tp(
    trade: dict[str, Any],
    snap: dict[str, Any],
    *,
    exit_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Flag when price reached a favorable excursion / TP zone then gave back."""
    reasons: list[str] = []
    side = str(trade.get("side") or "").upper()
    entry = _f(trade.get("entry_price"))
    exit_px = _f(trade.get("exit_price"))
    close_reason = str(trade.get("close_reason") or "").lower()
    outcome = str(trade.get("trade_outcome") or "")
    pnl = _f(trade.get("realized_pnl"))
    ctx = exit_context or {}
    if not ctx and isinstance(snap.get("exit_context"), dict):
        ctx = dict(snap.get("exit_context") or {})

    giveback_tokens = (
        "giveback",
        "gave_back",
        "tp_missed",
        "missed_tp",
        "trail_late",
        "trailing_late",
        "reverse_after_profit",
        "profit_reversal",
        "mfe_giveback",
    )
    if any(tok in close_reason for tok in giveback_tokens):
        reasons.append(f"close_reason:{close_reason or 'giveback'}")

    tps = _tp_levels(trade, snap)
    tp1 = tps[0] if tps else 0.0

    mfe_price = _f(
        ctx.get("max_favorable_price")
        or ctx.get("mfe_price")
        or ctx.get("peak_price")
        or snap.get("max_favorable_price")
    )
    mfe_pct = ctx.get("mfe_pct")
    mfe_r = ctx.get("mfe_r") or ctx.get("max_favorable_r")

    if mfe_price <= 0:
        # Derive from recorded high/low in exit context if present
        if side == "LONG":
            mfe_price = _f(ctx.get("high") or ctx.get("session_high"))
        elif side == "SHORT":
            mfe_price = _f(ctx.get("low") or ctx.get("session_low"))

    stop = _f((trade.get("sl_tp_levels") or {}).get("stop_loss"))
    risk = abs(entry - stop) if entry > 0 and stop > 0 else 0.0

    favorable = 0.0
    if entry > 0 and mfe_price > 0:
        if side == "LONG":
            favorable = mfe_price - entry
        elif side == "SHORT":
            favorable = entry - mfe_price

    # Reached TP1 (or ≥1R) then closed worse → should have taken TP earlier
    reached_tp = False
    if tp1 > 0 and mfe_price > 0:
        if side == "LONG" and mfe_price >= tp1:
            reached_tp = True
        if side == "SHORT" and mfe_price <= tp1:
            reached_tp = True
    if risk > 0 and favorable >= risk * 1.0:
        # at least 1R excursion
        if mfe_r is None:
            mfe_r = favorable / risk

    if reached_tp:
        reasons.append("mfe_reached_tp1")
    if mfe_r is not None and _f(mfe_r) >= 1.0:
        reasons.append(f"mfe_r_{round(_f(mfe_r), 2)}")
    if mfe_pct is not None and _f(mfe_pct) >= 0.4:
        reasons.append(f"mfe_pct_{round(_f(mfe_pct), 3)}")

    gave_back = False
    if favorable > 0 and entry > 0 and exit_px > 0:
        if side == "LONG":
            final_move = exit_px - entry
        else:
            final_move = entry - exit_px
        # Gave back ≥60% of MFE, or flipped from +MFE to loss/breakeven
        if favorable > 0 and final_move < favorable * 0.4:
            gave_back = True
            reasons.append(
                f"gave_back_mfe_to_{round(final_move / favorable * 100.0, 1)}pct_retained"
            )
        if favorable > 0 and (outcome == "loss" or pnl < -1e-9) and (
            reached_tp or (mfe_r is not None and _f(mfe_r) >= 1.0) or favorable >= risk * 0.8
        ):
            gave_back = True
            reasons.append("profit_excursion_then_loss")

    # Prior partials only (ignore the final close row itself)
    partials = [
        p
        for p in list(trade.get("partials") or [])
        if isinstance(p, dict) and not p.get("final")
    ]
    peak_partial = 0.0
    for p in partials:
        peak_partial = max(peak_partial, _f(p.get("realized_pnl_delta")))
    if peak_partial > 0.05 and (outcome == "loss" or pnl < -1e-9) and pnl < peak_partial * 0.35:
        reasons.append("partial_peak_then_weak_final")
        gave_back = True

    # Score/signal exit after large favorable move without hitting TP
    if any(tok in close_reason for tok in ("score_exit", "signal_flip", "time_stop")):
        if reached_tp or (mfe_r is not None and _f(mfe_r) >= 1.2):
            reasons.append("exited_via_signal_after_tp_zone")

    flagged = bool(reasons) and (gave_back or reached_tp or any(
        str(r).startswith("close_reason") for r in reasons
    ))
    # Require real evidence of giveback or explicit close token — not just "had a TP level"
    if flagged and not (
        gave_back
        or any(str(r).startswith("close_reason") for r in reasons)
        or "exited_via_signal_after_tp_zone" in reasons
    ):
        # reached TP in MFE but still closed at/near TP as win → not a miss
        if outcome == "win" and pnl > 0 and not gave_back:
            flagged = False

    return {
        "id": "early_tp_missed",
        "question": OUTCOME_QUESTIONS_BN["early_tp_missed"],
        "flagged": bool(flagged),
        "confidence": "high" if reached_tp and gave_back else ("medium" if flagged else "low"),
        "evidence": reasons if flagged else reasons[:2],
        "label": OUTCOME_QUESTION_LABELS["early_tp_missed"],
        "mfe_price": mfe_price or None,
        "tp1": tp1 or None,
    }


def analyze_trade_outcome(
    trade: dict[str, Any],
    *,
    all_trades: list[dict[str, Any]] | None = None,
    exit_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the 7 per-trade questions on any closed trade (win / loss / flat)."""
    if str(trade.get("status") or "") not in {"closed", ""} and trade.get("exit_price") is None:
        return {
            "ok": True,
            "applicable": False,
            "reason": "trade_not_closed",
            "position_id": trade.get("position_id"),
        }

    snap = _snap(trade)
    if exit_context:
        snap = {**snap, "exit_context": exit_context}

    # Reuse proven loss-analysis detectors for shared questions
    late = _factor_late_entry(trade, snap)
    late["question"] = OUTCOME_QUESTIONS_BN["late_entry"]
    late["label"] = OUTCOME_QUESTION_LABELS["late_entry"]

    sweep = _factor_wrong_sweep(trade, snap)
    sweep["question"] = OUTCOME_QUESTIONS_BN["wrong_liquidity_sweep"]
    sweep["label"] = OUTCOME_QUESTION_LABELS["wrong_liquidity_sweep"]

    pullback = _factor_weak_pullback(trade, snap)

    stop = _factor_stop_too_tight(trade, snap)
    stop["question"] = OUTCOME_QUESTIONS_BN["stop_too_tight"]
    stop["label"] = OUTCOME_QUESTION_LABELS["stop_too_tight"]

    htf = _factor_htf_conflict(trade, snap)
    htf["question"] = OUTCOME_QUESTIONS_BN["htf_conflict"]
    htf["label"] = OUTCOME_QUESTION_LABELS["htf_conflict"]

    fut = _factor_futures_contrary(trade, snap)
    fut["question"] = OUTCOME_QUESTIONS_BN["futures_contrary"]
    fut["label"] = OUTCOME_QUESTION_LABELS["futures_contrary"]

    early_tp = _factor_early_tp(trade, snap, exit_context=exit_context)

    questions = [late, sweep, pullback, stop, htf, fut, early_tp]
    flagged = [q for q in questions if q.get("flagged")]
    primary = None
    for qid in OUTCOME_QUESTION_IDS:
        hit = next((q for q in flagged if q.get("id") == qid), None)
        if hit:
            primary = hit
            break

    outcome = str(trade.get("trade_outcome") or "")
    pnl = _f(trade.get("realized_pnl"))
    loss_block = None
    if outcome == "loss" or pnl < -1e-9:
        # Keep Loss Analysis Engine payload for backward-compatible UI
        loss_block = analyze_losing_trade(
            trade, all_trades=all_trades, exit_context=exit_context
        )
        # Ensure new factors appear on loss reviews too
        if isinstance(loss_block, dict) and loss_block.get("applicable"):
            extra = [pullback, early_tp]
            existing_ids = {q.get("id") for q in (loss_block.get("questions") or [])}
            merged_qs = list(loss_block.get("questions") or [])
            for ex in extra:
                if ex.get("id") not in existing_ids:
                    merged_qs.append(ex)
            loss_block = {
                **loss_block,
                "questions": merged_qs,
                "flagged_ids": [q["id"] for q in merged_qs if q.get("flagged")],
                "flagged_count": sum(1 for q in merged_qs if q.get("flagged")),
                "outcome_learning_linked": True,
            }
            if not loss_block.get("primary_cause") and primary:
                loss_block["primary_cause"] = primary.get("id")
                loss_block["primary_label"] = primary.get("label")

    return {
        "ok": True,
        "applicable": True,
        "engine": "trade_outcome_learning_v1",
        "position_id": trade.get("position_id"),
        "symbol": trade.get("symbol"),
        "side": trade.get("side"),
        "strategy_name": trade.get("strategy_name"),
        "trade_outcome": outcome or ("loss" if pnl < -1e-9 else ("win" if pnl > 1e-9 else "breakeven")),
        "realized_pnl": round(pnl, 6),
        "close_reason": trade.get("close_reason"),
        "questions": questions,
        "flagged_ids": [q["id"] for q in flagged],
        "flagged_count": len(flagged),
        "primary_lesson": (primary or {}).get("id"),
        "primary_label": (primary or {}).get("label"),
        "primary_evidence": (primary or {}).get("evidence") or [],
        "clean_outcome": len(flagged) == 0,
        "loss_analysis": loss_block,
        "auto_mutation_allowed": False,
        "mutation_rule": MUTATION_RULE,
        "note": (
            "Heuristic post-trade lessons from entry snapshot + exit context — "
            "never auto-changes strategy or thresholds; Backtest + Paper required "
            "before any new version. Not a profitability promise; no invented fills."
        ),
        "fills_invented": False,
        "profitability_promised": False,
    }


def strategy_loss_ranking(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Answer: কোন Strategy সবচেয়ে বেশি Loss করছে?"""
    closed = [t for t in trades if t.get("status") == "closed"]
    rows = strategy_breakdown(closed)
    ranked = []
    for row in rows:
        name = row["strategy_name"]
        subset = [t for t in closed if str(t.get("strategy_name") or "Unknown") == name]
        loss_pnl = sum(_f(t.get("realized_pnl")) for t in subset if _f(t.get("realized_pnl")) < 0)
        win_pnl = sum(_f(t.get("realized_pnl")) for t in subset if _f(t.get("realized_pnl")) > 0)
        ranked.append(
            {
                **row,
                "gross_loss": round(abs(loss_pnl), 6),
                "gross_win": round(win_pnl, 6),
                "loss_count": row.get("losses"),
                # Review signal only — NEVER auto-applied
                "recommendation": row.get("recommendation"),
                "auto_apply": False,
                "auto_mutation_allowed": False,
                "requires_backtest_and_paper": True,
                "proposal_only": True,
            }
        )
    ranked.sort(
        key=lambda r: (
            -_f(r.get("gross_loss")),
            -int(r.get("loss_count") or 0),
            _f(r.get("net_pnl")),
        )
    )
    worst = ranked[0] if ranked else None
    return {
        "ok": True,
        "question": "কোন Strategy সবচেয়ে বেশি Loss করছে?",
        "question_en": "Which strategy is losing the most?",
        "ranked": ranked,
        "worst_strategy": (
            {
                "strategy_name": worst.get("strategy_name"),
                "gross_loss": worst.get("gross_loss"),
                "loss_count": worst.get("loss_count"),
                "net_pnl": worst.get("net_pnl"),
                "profit_factor": worst.get("profit_factor"),
            }
            if worst and _f(worst.get("gross_loss")) > 0
            else None
        ),
        "auto_mutation_allowed": False,
        "mutation_rule": MUTATION_RULE,
        "note": (
            "Ranking is diagnostic only. Do not disable strategies or lower "
            "thresholds from this view — ship a new version via Backtest + Paper first."
        ),
    }


def aggregate_outcome_learning(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Dashboard aggregate for Trade Outcome Learning."""
    closed = [t for t in trades if t.get("status") == "closed"]
    reviews: list[dict[str, Any]] = []
    counts = {k: 0 for k in OUTCOME_QUESTION_IDS}
    primary_counts = {k: 0 for k in OUTCOME_QUESTION_IDS}
    clean_n = 0
    for t in closed:
        existing = t.get("outcome_learning")
        if isinstance(existing, dict) and existing.get("applicable"):
            review = existing
        else:
            review = analyze_trade_outcome(t, all_trades=trades)
        reviews.append(
            {
                "position_id": review.get("position_id"),
                "symbol": review.get("symbol"),
                "side": review.get("side"),
                "strategy_name": review.get("strategy_name"),
                "trade_outcome": review.get("trade_outcome"),
                "realized_pnl": review.get("realized_pnl"),
                "primary_lesson": review.get("primary_lesson"),
                "primary_label": review.get("primary_label"),
                "flagged_ids": review.get("flagged_ids") or [],
                "clean_outcome": bool(review.get("clean_outcome")),
            }
        )
        if review.get("clean_outcome"):
            clean_n += 1
        for fid in review.get("flagged_ids") or []:
            if fid in counts:
                counts[fid] += 1
        pl = review.get("primary_lesson")
        if pl in primary_counts:
            primary_counts[pl] += 1

    cause_rows = [
        {
            "id": qid,
            "label": OUTCOME_QUESTION_LABELS[qid],
            "question": OUTCOME_QUESTIONS_BN[qid],
            "flagged_count": counts[qid],
            "primary_count": primary_counts[qid],
            "share_of_closed_pct": round(counts[qid] / len(closed) * 100.0, 1) if closed else 0.0,
        }
        for qid in OUTCOME_QUESTION_IDS
    ]
    cause_rows.sort(key=lambda r: (-r["flagged_count"], r["id"]))

    ranking = strategy_loss_ranking(trades)
    spa = strategy_performance_analysis(trades)

    return {
        "ok": True,
        "engine": "trade_outcome_learning_v1",
        "closed_count": len(closed),
        "reviewed": len(reviews),
        "clean_count": clean_n,
        "lesson_frequency": cause_rows,
        "primary_lesson_counts": primary_counts,
        "recent_reviews": reviews[:40],
        "strategy_loss_ranking": ranking,
        "strategy_performance": {
            "headline": spa.get("headline"),
            "strategy_rows": spa.get("strategy_rows"),
            "priority_metrics": spa.get("priority_metrics"),
        },
        "questions": [
            {
                "id": qid,
                "label": OUTCOME_QUESTION_LABELS[qid],
                "question": OUTCOME_QUESTIONS_BN[qid],
            }
            for qid in OUTCOME_QUESTION_IDS
        ],
        "auto_mutation_allowed": False,
        "auto_mutation_forbidden": AUTO_MUTATION_FORBIDDEN,
        "mutation_rule": MUTATION_RULE,
        "note": (
            "Trade Outcome Learning reviews every close. Lessons are proposals only — "
            "strategy/threshold changes require Backtest + Paper on a new version."
        ),
        "profitability_promised": False,
        "fills_invented": False,
    }


def refuse_auto_mutation(
    *,
    action: str = "change_strategy_or_threshold",
    strategy_id: str | None = None,
    threshold_key: str | None = None,
    proposed: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Hard block — outcome learning must never mutate live config."""
    return {
        "ok": False,
        "applied": False,
        "error": "auto_mutation_forbidden",
        "action": action,
        "strategy_id": strategy_id,
        "threshold_key": threshold_key,
        "proposed": proposed or {},
        "auto_mutation_allowed": False,
        "mutation_rule": MUTATION_RULE,
        "required_path": ["backtest", "paper", "manual_promote"],
        "note": (
            "Loss/outcome learning cannot auto-change strategy or lower thresholds. "
            "Create a new version, Backtest, then Paper Test before Live."
        ),
    }


def apply_outcome_learning_mutations(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
    """Public API that always refuses automatic strategy/threshold changes."""
    return refuse_auto_mutation(
        action=str(_kwargs.get("action") or "apply_outcome_learning_mutations"),
        strategy_id=_kwargs.get("strategy_id"),
        threshold_key=_kwargs.get("threshold_key"),
        proposed=_kwargs.get("proposed") if isinstance(_kwargs.get("proposed"), dict) else {},
    )


# Re-export loss factor ids for dashboards that still read Loss Analysis
__all__ = [
    "AUTO_MUTATION_FORBIDDEN",
    "MUTATION_RULE",
    "OUTCOME_QUESTION_IDS",
    "OUTCOME_QUESTION_LABELS",
    "OUTCOME_QUESTIONS_BN",
    "aggregate_outcome_learning",
    "analyze_trade_outcome",
    "apply_outcome_learning_mutations",
    "refuse_auto_mutation",
    "strategy_loss_ranking",
    "LOSS_FACTOR_IDS",
    "LOSS_FACTOR_LABELS",
]
