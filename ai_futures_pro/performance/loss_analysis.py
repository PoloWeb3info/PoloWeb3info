"""Loss Analysis Engine — every losing trade gets root-cause tags.

Questions answered per loss:
1. Was entry late?
2. Had a trend reversal already started?
3. Was the liquidity sweep misidentified?
4. Was the stop too tight?
5. Was there higher-timeframe conflict?
6. Did Funding / OI / Volume give contrary signals?
7. Was correlated exposure overcrowded at the same time?

Strategy Performance Analysis emphasises Net Profit, Profit Factor,
Expectancy and Maximum Drawdown — not Win Rate alone.
"""

from __future__ import annotations

from typing import Any

from ai_futures_pro.launch.production import correlation_family
from ai_futures_pro.performance.metrics import compute_performance, strategy_breakdown


LOSS_FACTOR_IDS = (
    "late_entry",
    "trend_reversal",
    "wrong_liquidity_sweep",
    "stop_too_tight",
    "htf_conflict",
    "futures_contrary",
    "correlated_overexposure",
)

LOSS_FACTOR_LABELS = {
    "late_entry": "Entry was late (chase / delayed fill)",
    "trend_reversal": "Trend reversal already underway",
    "wrong_liquidity_sweep": "Liquidity sweep misidentified",
    "stop_too_tight": "Stop-loss too tight vs noise/ATR",
    "htf_conflict": "Higher-timeframe conflict at entry",
    "futures_contrary": "Funding / OI / Volume contrary to side",
    "correlated_overexposure": "Correlated coin overcrowding at entry",
}

# Priority when several factors fire (primary cause for UI)
_FACTOR_PRIORITY = list(LOSS_FACTOR_IDS)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _snap(trade: dict[str, Any]) -> dict[str, Any]:
    return dict(trade.get("analysis_snapshot") or {})


def _peers_open_at_entry(
    trade: dict[str, Any],
    all_trades: list[dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Other positions that were open when this trade opened."""
    opened = _f(trade.get("opened_at"))
    closed_at = _f(trade.get("closed_at")) or opened
    pid = str(trade.get("position_id") or trade.get("id") or "")
    peers: list[dict[str, Any]] = []
    for t in all_trades or []:
        other_pid = str(t.get("position_id") or t.get("id") or "")
        if other_pid and other_pid == pid:
            continue
        t_open = _f(t.get("opened_at"))
        t_close = _f(t.get("closed_at"))
        if t_open <= 0:
            continue
        # Overlap at this trade's open instant
        still_open = t_close <= 0 or t_close >= opened
        if t_open <= opened and still_open:
            peers.append(t)
        # Also catch peers that opened during this trade's life (crowding)
        elif opened < t_open <= closed_at and (t_close <= 0 or t_close >= opened):
            peers.append(t)
    return peers


def _factor_late_entry(trade: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    entry_reason = str(trade.get("entry_reason") or snap.get("entry_reason") or "").lower()
    zone = str((snap.get("structure") or {}).get("zone") or snap.get("zone") or "").lower()
    side = str(trade.get("side") or "").upper()
    candle = snap.get("candle_entry_quality") or {}
    gates = (candle.get("gates") if isinstance(candle, dict) else None) or {}
    adv = snap.get("advanced_entry") or {}
    adv_gates = (adv.get("gates") if isinstance(adv, dict) else None) or {}

    delay_s = _f(trade.get("opened_at")) - _f(trade.get("signal_generation_time"))
    if delay_s > 180:  # >3 min after signal stamp
        reasons.append(f"signal_to_open_delay_{int(delay_s)}s")

    chase_tokens = (
        "chase",
        "marubozu",
        "extended",
        "hh_supply",
        "ll_demand",
        "breakout_exception",
        "no_pullback",
        "momentum_chase",
        "hh_chase",
    )
    # Ignore catalog names inside strategies=… suffix of entry_reason
    reason_core = entry_reason.split("strategies=")[0]
    if any(tok in reason_core for tok in chase_tokens):
        reasons.append("entry_reason_chase_or_extended")

    if side == "LONG" and zone in {"supply", "resistance"}:
        reasons.append("long_into_supply_zone")
    if side == "SHORT" and zone in {"demand", "support"}:
        reasons.append("short_into_demand_zone")

    if gates and gates.get("pullback_zone") is False:
        reasons.append("pullback_gate_failed_at_entry")
    if adv_gates and adv_gates.get("pullback") is False:
        reasons.append("advanced_pullback_not_confirmed")

    late = snap.get("late_entry") or {}
    if isinstance(late, dict):
        if late.get("late") or late.get("status") == "late_entry_block":
            reasons.append(f"late_entry_engine:{late.get('primary') or 'blocked'}")
        ext = late.get("extension") or {}
        if ext.get("hard_extended") or (
            isinstance(ext.get("atr"), (int, float)) and float(ext["atr"]) >= 1.5
        ):
            reasons.append("late_entry_atr_extension")
        if (late.get("missed_entry") or {}).get("fomo_blocked"):
            reasons.append("missed_entry_fomo")

    # Large adverse move from entry to exit relative to planned SL → late chase into move
    entry = _f(trade.get("entry_price"))
    exit_px = _f(trade.get("exit_price"))
    stop = _f((trade.get("sl_tp_levels") or {}).get("stop_loss"))
    if entry > 0 and stop > 0 and exit_px > 0:
        planned = abs(entry - stop)
        adverse = abs(exit_px - entry)
        if planned > 0 and adverse > planned * 1.5 and str(trade.get("close_reason") or "").find("stop") < 0:
            # blew past SL plan without protective — often late entry into impulse
            pass
        # Entry near opposing extreme: long entry within 0.15% of recent high proxy via zone
        if side == "LONG" and zone == "supply" and adverse > 0:
            reasons.append("long_near_supply_then_failed")

    flagged = bool(reasons)
    return {
        "id": "late_entry",
        "question": "Entry কি দেরিতে হয়েছিল?",
        "flagged": flagged,
        "confidence": "medium" if flagged else "low",
        "evidence": reasons,
        "label": LOSS_FACTOR_LABELS["late_entry"],
    }


def _factor_trend_reversal(trade: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    close_reason = str(trade.get("close_reason") or "").lower()
    regime = str((snap.get("advanced_entry") or {}).get("regime") or snap.get("regime") or "").lower()
    mtf = snap.get("multi_timeframe") or {}
    alignment = str(mtf.get("alignment") or "").lower()
    decision = str(snap.get("decision") or trade.get("side") or "").upper()

    flip_tokens = (
        "score_exit",
        "signal_flip",
        "side_flip",
        "against_position",
        "regime_reversal",
        "choch",
        "structure_break",
    )
    if any(tok in close_reason for tok in flip_tokens):
        reasons.append(f"close_reason:{close_reason or 'flip'}")

    if "reversal" in regime:
        reasons.append("entry_regime_already_reversal")

    # Structure: CHoCH against side at entry (HTF alignment alone → htf_conflict)
    structure = snap.get("structure") or {}
    event = str(structure.get("event") or structure.get("bos_choch") or "").lower()
    if decision == "LONG" and ("choch_down" in event or "bos_down" in event):
        reasons.append("structure_event_against_long")
    if decision == "SHORT" and ("choch_up" in event or "bos_up" in event):
        reasons.append("structure_event_against_short")

    exit_ctx = snap.get("exit_context") if isinstance(snap.get("exit_context"), dict) else {}
    exit_align = str((exit_ctx.get("multi_timeframe") or {}).get("alignment") or "").lower()
    entry_align = alignment
    if entry_align and exit_align and entry_align != exit_align:
        if exit_align in {"conflict", "counter_trend", "diverging", "opposed"}:
            reasons.append(f"mtf_flipped_{entry_align}_to_{exit_align}")

    flagged = bool(reasons)
    return {
        "id": "trend_reversal",
        "question": "Trend reversal শুরু হয়েছিল কি?",
        "flagged": flagged,
        "confidence": "high" if reasons and str(reasons[0]).startswith("close_reason") else "medium",
        "evidence": reasons,
        "label": LOSS_FACTOR_LABELS["trend_reversal"],
    }


def _factor_wrong_sweep(trade: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    side = str(trade.get("side") or "").upper()
    adv = snap.get("advanced_entry") or {}
    steps = (adv.get("steps") if isinstance(adv, dict) else None) or {}
    sweep = steps.get("2_liquidity_sweep") or snap.get("liquidity_sweep") or {}
    liq = snap.get("liquidity") or {}
    sweeps = list(liq.get("sweeps") or [])

    matched = sweep.get("sweep") if isinstance(sweep, dict) else None
    proxy = ""
    if isinstance(matched, dict):
        proxy = str(matched.get("proxy") or matched.get("side") or "")
    elif matched:
        proxy = str(matched)

    if "proxy" in proxy.lower() or "choch" in proxy.lower():
        reasons.append(f"sweep_via_proxy:{proxy}")

    # Soft pass without hard sweep reclaim
    if isinstance(sweep, dict) and sweep.get("ok") and sweep.get("soft"):
        reasons.append("soft_sweep_pass")

    # Side mismatch: long after bearish sweep or short after bullish
    bull = any(str(s.get("side") or "") == "bullish_sweep" for s in sweeps if isinstance(s, dict))
    bear = any(str(s.get("side") or "") == "bearish_sweep" for s in sweeps if isinstance(s, dict))
    if side == "LONG" and bear and not bull:
        reasons.append("long_after_bearish_sweep_only")
    if side == "SHORT" and bull and not bear:
        reasons.append("short_after_bullish_sweep_only")

    # Claimed sweep OK but protective stop hit quickly → likely fake sweep
    close_reason = str(trade.get("close_reason") or "").lower()
    hold_s = _f(trade.get("closed_at")) - _f(trade.get("opened_at"))
    if isinstance(sweep, dict) and sweep.get("ok") and "stop" in close_reason and 0 < hold_s < 900:
        reasons.append("sweep_ok_but_stopped_within_15m")

    flagged = bool(reasons)
    return {
        "id": "wrong_liquidity_sweep",
        "question": "Liquidity sweep ভুলভাবে শনাক্ত হয়েছিল?",
        "flagged": flagged,
        "confidence": "medium" if flagged else "low",
        "evidence": reasons,
        "label": LOSS_FACTOR_LABELS["wrong_liquidity_sweep"],
    }


def _factor_stop_too_tight(trade: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    entry = _f(trade.get("entry_price"))
    stop = _f((trade.get("sl_tp_levels") or {}).get("stop_loss"))
    atr = _f(snap.get("atr") or (snap.get("technical") or {}).get("atr"))
    quality = ((snap.get("advanced_entry") or {}).get("steps") or {}).get("5_entry_quality") or {}
    stop_atr = _f(quality.get("stop_atr_mult") if isinstance(quality, dict) else 0)

    if entry > 0 and stop > 0:
        dist = abs(entry - stop)
        dist_pct = dist / entry * 100.0
        if dist_pct < 0.25:
            reasons.append(f"stop_distance_pct_{round(dist_pct, 4)}_lt_0.25")
        if atr > 0:
            mult = dist / atr
            if mult < 0.55:
                reasons.append(f"stop_atr_mult_{round(mult, 3)}_lt_0.55")
        if stop_atr > 0 and stop_atr < 0.55:
            reasons.append(f"quality_stop_atr_{round(stop_atr, 3)}")

    close_reason = str(trade.get("close_reason") or "").lower()
    hold_s = _f(trade.get("closed_at")) - _f(trade.get("opened_at"))
    if "stop" in close_reason and 0 < hold_s < 300 and reasons:
        reasons.append("stopped_within_5m")

    flagged = bool(reasons)
    return {
        "id": "stop_too_tight",
        "question": "SL কি খুব কাছাকাছি ছিল?",
        "flagged": flagged,
        "confidence": "high" if any("atr" in r for r in reasons) else "medium",
        "evidence": reasons,
        "label": LOSS_FACTOR_LABELS["stop_too_tight"],
        "stop_distance": round(abs(entry - stop), 8) if entry and stop else None,
        "atr": atr or None,
    }


def _factor_htf_conflict(trade: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    mtf = snap.get("multi_timeframe") or {}
    alignment = str(mtf.get("alignment") or "").lower()
    bias_1d = str(mtf.get("bias_1d") or mtf.get("d1") or "").lower()
    bias_4h = str(mtf.get("bias_4h") or mtf.get("h4") or "").lower()
    side = str(trade.get("side") or "").upper()
    risk_class = str(snap.get("risk_class") or "").lower()

    if alignment in {"conflict", "mixed", "counter_trend", "diverging", "opposed"}:
        reasons.append(f"alignment_{alignment}")
    if "counter" in risk_class:
        reasons.append(f"risk_class_{risk_class}")

    if side == "LONG":
        if "bear" in bias_1d:
            reasons.append("1d_bearish_vs_long")
        if "bear" in bias_4h:
            reasons.append("4h_bearish_vs_long")
    if side == "SHORT":
        if "bull" in bias_1d:
            reasons.append("1d_bullish_vs_short")
        if "bull" in bias_4h:
            reasons.append("4h_bullish_vs_short")

    blocks = snap.get("trade_blocks") or {}
    if isinstance(blocks, dict) and blocks.get("htf_conflict"):
        reasons.append("trade_block_htf_conflict_present")

    flagged = bool(reasons)
    return {
        "id": "htf_conflict",
        "question": "Higher timeframe conflict ছিল?",
        "flagged": flagged,
        "confidence": "high" if flagged else "low",
        "evidence": reasons,
        "label": LOSS_FACTOR_LABELS["htf_conflict"],
    }


def _factor_futures_contrary(trade: dict[str, Any], snap: dict[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    side = str(trade.get("side") or "").upper()
    fut = snap.get("futures") or snap.get("futures_data") or {}
    funding = fut.get("funding") if isinstance(fut.get("funding"), dict) else {}
    oi = fut.get("open_interest") if isinstance(fut.get("open_interest"), dict) else {}
    volume = fut.get("volume") if isinstance(fut.get("volume"), dict) else {}
    cvd = fut.get("cvd") if isinstance(fut.get("cvd"), dict) else {}
    special = snap.get("special_signals") or fut.get("special_signals") or {}

    rate = _f(funding.get("last_funding_rate") or funding.get("rate") or fut.get("funding_rate"))
    imbalance = str(funding.get("imbalance") or "").lower()
    oi_dir = str(oi.get("direction") or fut.get("oi_direction") or "").lower()
    oi_change = oi.get("oi_change_pct")
    if oi_change is None:
        oi_change = fut.get("oi_change_pct")

    # Crowded long / short against our side
    if side == "LONG":
        if rate > 0.0003 or imbalance == "longs_pay_shorts":
            reasons.append("funding_crowded_long_vs_long_entry")
        if oi_dir == "decreasing" or (oi_change is not None and _f(oi_change) < -1.0):
            reasons.append("oi_falling_on_long")
        cvd_side = str(cvd.get("bias") or cvd.get("side") or fut.get("cvd_bias") or "").lower()
        if "sell" in cvd_side or cvd_side == "bearish":
            reasons.append("cvd_sell_vs_long")
        vol_confirm = volume.get("confirm") if isinstance(volume, dict) else fut.get("volume_confirm")
        if vol_confirm is False or str(volume.get("trend") or "").lower() in {"falling", "dry"}:
            reasons.append("volume_not_confirming_long")
    elif side == "SHORT":
        if rate < -0.0003 or imbalance == "shorts_pay_longs":
            reasons.append("funding_crowded_short_vs_short_entry")
        if oi_dir == "decreasing" or (oi_change is not None and _f(oi_change) < -1.0):
            reasons.append("oi_falling_on_short")
        cvd_side = str(cvd.get("bias") or cvd.get("side") or fut.get("cvd_bias") or "").lower()
        if "buy" in cvd_side or cvd_side == "bullish":
            reasons.append("cvd_buy_vs_short")
        vol_confirm = volume.get("confirm") if isinstance(volume, dict) else fut.get("volume_confirm")
        if vol_confirm is False or str(volume.get("trend") or "").lower() in {"falling", "dry"}:
            reasons.append("volume_not_confirming_short")

    # Explicit special-signal conflict (Price↑+OI↓ etc.)
    if isinstance(special, dict):
        text = str(special.get("summary") or special.get("label") or special).lower()
        if side == "LONG" and ("price↑" in text or "price up" in text) and ("oi↓" in text or "oi down" in text):
            reasons.append("special_price_up_oi_down")
        if side == "SHORT" and ("price↓" in text or "price down" in text) and ("oi↓" in text or "oi down" in text):
            reasons.append("special_price_down_oi_down")

    blocks = snap.get("trade_blocks") or {}
    if isinstance(blocks, dict) and blocks.get("no_volume_confirmation"):
        reasons.append("trade_block_no_volume")

    flagged = bool(reasons)
    return {
        "id": "futures_contrary",
        "question": "Funding/OI/Volume কি বিপরীত সংকেত দিয়েছিল?",
        "flagged": flagged,
        "confidence": "medium" if flagged else "low",
        "evidence": reasons,
        "label": LOSS_FACTOR_LABELS["futures_contrary"],
    }


def _factor_correlated(
    trade: dict[str, Any],
    peers: list[dict[str, Any]],
) -> dict[str, Any]:
    reasons: list[str] = []
    sym = str(trade.get("symbol") or "")
    fam = correlation_family(sym)
    side = str(trade.get("side") or "").upper()
    same_fam = []
    for p in peers:
        pf = correlation_family(str(p.get("symbol") or ""))
        if pf == fam:
            same_fam.append(
                {
                    "symbol": p.get("symbol"),
                    "side": p.get("side"),
                    "family": pf,
                }
            )

    # Deduplicate by symbol
    seen = set()
    uniq = []
    for row in same_fam:
        s = str(row.get("symbol") or "")
        if s and s not in seen and s.upper() != sym.upper():
            seen.add(s)
            uniq.append(row)

    same_side = [r for r in uniq if str(r.get("side") or "").upper() == side]
    if len(same_side) >= 1 and not fam.startswith("solo:"):
        reasons.append(
            f"correlated_peers_{len(same_side)}_in_{fam}:"
            + ",".join(str(r.get("symbol")) for r in same_side[:4])
        )
    elif len(uniq) >= 2:
        # Even solo families: ≥2 other opens at once is overcrowding risk
        reasons.append(f"multi_open_peers_{len(uniq)}")

    flagged = bool(reasons)
    return {
        "id": "correlated_overexposure",
        "question": "একই সময়ে correlated coin-এ অতিরিক্ত position ছিল?",
        "flagged": flagged,
        "confidence": "high" if same_side else "medium",
        "evidence": reasons,
        "label": LOSS_FACTOR_LABELS["correlated_overexposure"],
        "family": fam,
        "peers": uniq[:8],
    }


def analyze_losing_trade(
    trade: dict[str, Any],
    *,
    all_trades: list[dict[str, Any]] | None = None,
    exit_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the 7-question loss review for one closed losing trade."""
    outcome = str(trade.get("trade_outcome") or "")
    pnl = _f(trade.get("realized_pnl"))
    is_loss = outcome == "loss" or (outcome != "win" and pnl < -1e-9)
    if not is_loss:
        return {
            "ok": True,
            "applicable": False,
            "reason": "not_a_losing_trade",
            "position_id": trade.get("position_id"),
            "symbol": trade.get("symbol"),
        }

    snap = _snap(trade)
    if exit_context:
        # Non-destructive merge of exit-time hints (does not invent fills)
        snap = {**snap, "exit_context": exit_context}

    peers = _peers_open_at_entry(trade, all_trades)
    factors = [
        _factor_late_entry(trade, snap),
        _factor_trend_reversal(trade, snap),
        _factor_wrong_sweep(trade, snap),
        _factor_stop_too_tight(trade, snap),
        _factor_htf_conflict(trade, snap),
        _factor_futures_contrary(trade, snap),
        _factor_correlated(trade, peers),
    ]
    flagged = [f for f in factors if f.get("flagged")]
    primary = None
    for fid in _FACTOR_PRIORITY:
        hit = next((f for f in flagged if f.get("id") == fid), None)
        if hit:
            primary = hit
            break

    return {
        "ok": True,
        "applicable": True,
        "engine": "loss_analysis_engine_v1",
        "position_id": trade.get("position_id"),
        "symbol": trade.get("symbol"),
        "side": trade.get("side"),
        "strategy_name": trade.get("strategy_name"),
        "realized_pnl": round(pnl, 6),
        "close_reason": trade.get("close_reason"),
        "questions": factors,
        "flagged_ids": [f["id"] for f in flagged],
        "flagged_count": len(flagged),
        "primary_cause": (primary or {}).get("id"),
        "primary_label": (primary or {}).get("label"),
        "primary_evidence": (primary or {}).get("evidence") or [],
        "unknown": len(flagged) == 0,
        "note": (
            "Heuristic attribution from entry snapshot + close reason — "
            "not a profitability promise; no invented fills"
        ),
        "fills_invented": False,
    }


def aggregate_loss_analysis(trades: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarise loss causes across closed losing trades."""
    losses = [
        t
        for t in trades
        if t.get("status") == "closed"
        and (
            t.get("trade_outcome") == "loss"
            or _f(t.get("realized_pnl")) < -1e-9
        )
    ]
    reviews = []
    counts = {k: 0 for k in LOSS_FACTOR_IDS}
    primary_counts = {k: 0 for k in LOSS_FACTOR_IDS}
    unknown_n = 0
    for t in losses:
        # Prefer persisted analysis
        existing = t.get("loss_analysis")
        if isinstance(existing, dict) and existing.get("applicable"):
            review = existing
        else:
            review = analyze_losing_trade(t, all_trades=trades)
        reviews.append(
            {
                "position_id": review.get("position_id"),
                "symbol": review.get("symbol"),
                "side": review.get("side"),
                "strategy_name": review.get("strategy_name"),
                "realized_pnl": review.get("realized_pnl"),
                "primary_cause": review.get("primary_cause"),
                "primary_label": review.get("primary_label"),
                "flagged_ids": review.get("flagged_ids") or [],
                "unknown": bool(review.get("unknown")),
            }
        )
        if review.get("unknown"):
            unknown_n += 1
        for fid in review.get("flagged_ids") or []:
            if fid in counts:
                counts[fid] += 1
        pc = review.get("primary_cause")
        if pc in primary_counts:
            primary_counts[pc] += 1

    cause_rows = [
        {
            "id": fid,
            "label": LOSS_FACTOR_LABELS[fid],
            "flagged_count": counts[fid],
            "primary_count": primary_counts[fid],
            "share_of_losses_pct": round(counts[fid] / len(losses) * 100.0, 1) if losses else 0.0,
        }
        for fid in LOSS_FACTOR_IDS
    ]
    cause_rows.sort(key=lambda r: (-r["flagged_count"], r["id"]))

    return {
        "ok": True,
        "engine": "loss_analysis_engine_v1",
        "loss_count": len(losses),
        "reviewed": len(reviews),
        "unknown_count": unknown_n,
        "cause_frequency": cause_rows,
        "primary_cause_counts": primary_counts,
        "recent_losses": reviews[:30],
        "questions": [
            {"id": k, "label": LOSS_FACTOR_LABELS[k]} for k in LOSS_FACTOR_IDS
        ],
        "note": "Use cause frequency to tune entry filters — not a profitability promise",
    }


def strategy_performance_analysis(
    trades: list[dict[str, Any]],
    *,
    start_equity: float = 300.0,
) -> dict[str, Any]:
    """Strategy Performance — Net Profit, PF, Expectancy, Max DD first."""
    perf = compute_performance(trades, start_equity=start_equity)
    closed = [t for t in trades if t.get("status") == "closed"]
    rows = strategy_breakdown(closed)

    # Enrich each strategy row with expectancy + simple max DD path
    enriched = []
    for row in rows:
        name = row["strategy_name"]
        subset = [t for t in closed if str(t.get("strategy_name") or "Unknown") == name]
        sub_perf = compute_performance(subset, start_equity=start_equity)
        enriched.append(
            {
                **row,
                "expectancy": sub_perf["expectancy"]["value"],
                "maximum_drawdown_pct": sub_perf["maximum_drawdown"]["maximum_drawdown_pct"],
                "maximum_drawdown_usdt": sub_perf["maximum_drawdown"]["maximum_drawdown_usdt"],
                "net_profit": row.get("net_pnl"),
            }
        )

    headline = {
        "net_profit": {
            "label": "Net Profit",
            "value": perf.get("net_pnl"),
            "unit": "USDT",
        },
        "profit_factor": {
            "label": "Profit Factor",
            "value": perf["profit_factor"]["value"],
            "undefined": perf["profit_factor"]["undefined"],
            "unit": "x",
        },
        "expectancy": {
            "label": "Expectancy",
            "value": perf["expectancy"]["value"],
            "unit": "USDT/trade",
        },
        "maximum_drawdown": {
            "label": "Maximum Drawdown",
            "value_pct": perf["maximum_drawdown"]["maximum_drawdown_pct"],
            "value_usdt": perf["maximum_drawdown"]["maximum_drawdown_usdt"],
            "unit": "%",
        },
        "win_rate": {
            "label": "Win Rate (secondary)",
            "value_pct": perf["win_rate"]["value_pct"],
            "unit": "%",
            "note": "Win rate alone is not the strategy score",
        },
    }

    return {
        "ok": True,
        "engine": "strategy_performance_analysis_v1",
        "headline": headline,
        "performance": perf,
        "strategy_rows": enriched,
        "priority_metrics": [
            "net_profit",
            "profit_factor",
            "expectancy",
            "maximum_drawdown",
        ],
        "win_rate_is_secondary": True,
        "note": (
            "Strategy Performance Analysis prioritises Net Profit, Profit Factor, "
            "Expectancy and Maximum Drawdown — Win Rate is secondary only"
        ),
        "profitability_promised": False,
        "fills_invented": False,
    }
