"""Upgrade 3 — Dynamic RR Engine.

Gross RR = |TP − Entry| / |Entry − SL| is necessary but not sufficient.
Gate on Net RR after fees, funding, slippage, partial-TP remaining risk,
and liquidity-executable TP levels.
"""

from __future__ import annotations

from typing import Any

ENGINE_NAME = "dynamic_rr_engine_v1"

# Thresholds — initial; validate via backtest before trusting live
MIN_GROSS_RR = 2.0
MIN_NET_RR = 1.5
DEFAULT_FEE_BPS_PER_SIDE = 4.0  # Binance USDT-M taker ~4 bps
DEFAULT_SLIPPAGE_BPS = 5.0
DEFAULT_SPREAD_BPS = 0.0
FUNDING_HOLD_INTERVALS = 1  # short-hold expectation (1 funding print)
MAX_TP_EXTEND_ATR = 6.0
MIN_BOOK_COVER_RATIO = 0.5  # opposing book top depth vs notional


def _f(v: Any, default: float | None = None) -> float | None:
    if v is None:
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def gross_rr(entry: float, stop: float, tp: float) -> float | None:
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    return abs(tp - entry) / risk


def _funding_rate(report: dict[str, Any] | None) -> float:
    """Signed last funding rate (e.g. 0.0001 = 1 bps). Missing → 0."""
    if not report:
        return 0.0
    fi = report.get("futures_intel") or report.get("futures_intelligence") or {}
    if not isinstance(fi, dict):
        fi = {}
    # Nested futures_data common on analysis payload
    nested = fi.get("futures_data") if isinstance(fi.get("futures_data"), dict) else {}
    funding = (
        fi.get("funding")
        or nested.get("funding")
        or report.get("funding")
        or {}
    )
    if not isinstance(funding, dict):
        return abs(_f(funding, 0.0) or 0.0)
    rate = _f(
        funding.get("last_funding_rate")
        or funding.get("rate")
        or funding.get("funding_rate")
        or report.get("funding_rate")
    )
    return abs(rate or 0.0)


def _order_book(report: dict[str, Any] | None) -> dict[str, Any]:
    if not report:
        return {}
    liq = report.get("liquidity") or {}
    if not isinstance(liq, dict):
        liq = {}
    book = liq.get("book") if isinstance(liq.get("book"), dict) else {}
    fi = report.get("futures_intel") or report.get("futures_intelligence") or {}
    if isinstance(fi, dict):
        nested = fi.get("futures_data") if isinstance(fi.get("futures_data"), dict) else {}
        book = (
            book
            or fi.get("order_book")
            or nested.get("order_book")
            or fi.get("book")
            or {}
        )
    return book if isinstance(book, dict) else {}


def extract_cost_inputs(
    report: dict[str, Any] | None = None,
    *,
    fee_bps_per_side: float | None = None,
    slippage_bps: float | None = None,
    spread_bps: float | None = None,
    funding_intervals: int | None = None,
) -> dict[str, Any]:
    report = report or {}
    book = _order_book(report)
    if spread_bps is None:
        spread_bps = _f(
            book.get("spread_bps")
            or (report.get("liquidity") or {}).get("spread_bps")
            or report.get("spread_bps")
        )
        if spread_bps is None:
            spread_bps = DEFAULT_SPREAD_BPS
    if slippage_bps is None:
        slippage_bps = _f(
            report.get("expected_slippage_bps")
            or (report.get("risk_control_center") or {}).get("maximum_slippage_bps")
        )
        if slippage_bps is None:
            slippage_bps = DEFAULT_SLIPPAGE_BPS
    if fee_bps_per_side is None:
        fee_bps_per_side = DEFAULT_FEE_BPS_PER_SIDE
    intervals = int(
        funding_intervals
        if funding_intervals is not None
        else FUNDING_HOLD_INTERVALS
    )
    fund_rate = _funding_rate(report)
    return {
        "fee_bps_per_side": float(fee_bps_per_side),
        "fee_bps_round_trip": float(fee_bps_per_side) * 2.0,
        "slippage_bps": float(slippage_bps),
        "spread_bps": float(spread_bps or 0.0),
        "funding_rate": fund_rate,
        "funding_intervals": max(0, intervals),
        "funding_bps": round(fund_rate * max(0, intervals) * 10_000.0, 6),
        "book": book,
    }


def cost_rr_drag(
    *,
    entry: float,
    stop: float,
    cost_bps: float,
) -> float | None:
    """Convert total cost bps into RR units relative to SL distance."""
    risk = abs(entry - stop)
    if entry <= 0 or risk <= 0:
        return None
    return (entry * (cost_bps / 10_000.0)) / risk


def partial_tp_risk_profile(
    entry: float,
    stop: float,
    take_profits: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    """Remaining position risk after each partial TP + weighted gross RR."""
    risk = abs(entry - stop)
    tps = list(take_profits or [])
    if risk <= 0 or not tps:
        return {
            "initial_risk_pct": 100.0,
            "legs": [],
            "weighted_gross_rr": None,
            "remaining_risk_pct_after_tp1": 100.0,
            "remaining_risk_note": "no_partials",
        }

    legs: list[dict[str, Any]] = []
    remaining_pct = 100.0
    weighted = 0.0
    weight_sum = 0.0
    after_tp1_remaining = None

    for i, tp in enumerate(tps):
        px = _f(tp.get("price"))
        close_pct = _f(tp.get("close_pct"), 0.0) or 0.0
        rr_i = gross_rr(entry, stop, px) if px is not None else None
        remaining_pct = max(0.0, remaining_pct - close_pct)
        leg = {
            "label": tp.get("label") or f"TP{i+1}",
            "price": px,
            "close_pct": close_pct,
            "gross_rr": round(rr_i, 4) if rr_i is not None else None,
            "remaining_position_pct": round(remaining_pct, 4),
            "remaining_risk_pct": round(remaining_pct, 4),  # same SL → risk scales with size
        }
        legs.append(leg)
        if rr_i is not None and close_pct > 0:
            weighted += rr_i * (close_pct / 100.0)
            weight_sum += close_pct / 100.0
        if i == 0:
            after_tp1_remaining = remaining_pct

    weighted_rr = (weighted / weight_sum) if weight_sum > 0 else None
    return {
        "initial_risk_pct": 100.0,
        "legs": legs,
        "weighted_gross_rr": round(weighted_rr, 4) if weighted_rr is not None else None,
        "remaining_risk_pct_after_tp1": (
            round(after_tp1_remaining, 4) if after_tp1_remaining is not None else 100.0
        ),
        "remaining_risk_note": (
            "After partial TP, leftover size still risks full SL distance"
        ),
    }


def liquidity_executable_tps(
    side: str,
    take_profits: list[dict[str, Any]] | None,
    *,
    book: dict[str, Any] | None = None,
    notional: float | None = None,
) -> dict[str, Any]:
    """Mark which TP levels have enough opposing book to be realistically fillable."""
    side_u = (side or "").upper()
    book = book or {}
    tps = list(take_profits or [])
    opposing = (
        _f(book.get("ask_notional_top"))
        if side_u == "LONG"
        else _f(book.get("bid_notional_top"))
    )
    # LONG exits sell into bids; SHORT exits buy into asks
    if side_u == "LONG":
        opposing = _f(book.get("bid_notional_top"))
    elif side_u == "SHORT":
        opposing = _f(book.get("ask_notional_top"))

    notion = _f(notional, 0.0) or 0.0
    cover = None
    if opposing is not None and notion > 0:
        cover = opposing / notion

    thin = bool(
        notion > 0
        and opposing is not None
        and cover is not None
        and cover < MIN_BOOK_COVER_RATIO
    )

    marked: list[dict[str, Any]] = []
    all_ok = True
    for i, tp in enumerate(tps):
        px = _f(tp.get("price"))
        close_pct = _f(tp.get("close_pct"), 0.0) or 0.0
        leg_notional = notion * (close_pct / 100.0) if notion else None
        leg_ok = True
        reason = None
        if thin and i == 0:
            # Primary TP must clear book cover; later TPs inherit caution
            leg_ok = False
            reason = "opposing_book_thin_vs_notional"
            all_ok = False
        elif thin and i > 0:
            reason = "opposing_book_thin_cascade"
            # Soft warn — still count as caution but don't hard-fail every rung
        marked.append(
            {
                "label": tp.get("label") or f"TP{i+1}",
                "price": px,
                "close_pct": close_pct,
                "executable": leg_ok,
                "leg_notional": round(leg_notional, 4) if leg_notional is not None else None,
                "reason": reason,
            }
        )

    # No book data → assume executable (don't invent liquidity, don't block)
    if opposing is None or notion <= 0:
        for m in marked:
            m["executable"] = True
            m["reason"] = m.get("reason") or "book_unavailable_assume_ok"
        all_ok = True

    return {
        "ok": all_ok,
        "opposing_notional_top": opposing,
        "position_notional": notion if notion > 0 else None,
        "cover_ratio": round(cover, 4) if cover is not None else None,
        "min_cover_ratio": MIN_BOOK_COVER_RATIO,
        "tps": marked,
        "thin_book": thin,
    }


def _tp1_for_target_rr(entry: float, stop: float, side: str, target_rr: float) -> float:
    risk = abs(entry - stop)
    side_u = side.upper()
    if side_u == "LONG":
        return entry + risk * target_rr
    return entry - risk * target_rr


def run_dynamic_rr_engine(
    *,
    side: str,
    entry: float,
    stop: float,
    take_profits: list[dict[str, Any]] | None = None,
    report: dict[str, Any] | None = None,
    notional: float | None = None,
    atr: float | None = None,
    min_gross_rr: float = MIN_GROSS_RR,
    min_net_rr: float = MIN_NET_RR,
    fee_bps_per_side: float | None = None,
    slippage_bps: float | None = None,
    spread_bps: float | None = None,
    funding_intervals: int | None = None,
    adjust_tp_to_meet_net: bool = True,
) -> dict[str, Any]:
    """Compute Gross + Net RR and optionally stretch TP1 to meet min Net RR."""
    side_u = (side or "").upper()
    entry_f = float(entry)
    stop_f = float(stop)
    tps = [dict(t) for t in (take_profits or [])]
    costs = extract_cost_inputs(
        report,
        fee_bps_per_side=fee_bps_per_side,
        slippage_bps=slippage_bps,
        spread_bps=spread_bps,
        funding_intervals=funding_intervals,
    )

    total_cost_bps = (
        costs["fee_bps_round_trip"]
        + costs["slippage_bps"]
        + costs["spread_bps"]
        + costs["funding_bps"]
    )
    drag = cost_rr_drag(entry=entry_f, stop=stop_f, cost_bps=total_cost_bps)

    tp1 = _f((tps[0] or {}).get("price")) if tps else None
    g_rr = gross_rr(entry_f, stop_f, tp1) if tp1 is not None else None
    n_rr = (g_rr - drag) if g_rr is not None and drag is not None else None

    adjusted = False
    adjust_note = None
    if (
        adjust_tp_to_meet_net
        and side_u in {"LONG", "SHORT"}
        and abs(entry_f - stop_f) > 0
        and (n_rr is None or n_rr < min_net_rr or g_rr is None or g_rr < min_gross_rr)
    ):
        # Need gross such that gross - drag >= min_net and gross >= min_gross
        need_gross = max(min_gross_rr, (min_net_rr + (drag or 0.0)))
        new_tp1 = _tp1_for_target_rr(entry_f, stop_f, side_u, need_gross)
        # Cap extension by ATR if known
        if atr and atr > 0:
            max_dist = atr * MAX_TP_EXTEND_ATR
            dist = abs(new_tp1 - entry_f)
            if dist > max_dist:
                new_tp1 = (
                    entry_f + max_dist
                    if side_u == "LONG"
                    else entry_f - max_dist
                )
                adjust_note = "tp1_capped_by_max_atr"
        if not tps:
            tps = [{"label": "TP1", "price": round(new_tp1, 8), "close_pct": 100.0}]
        else:
            tps[0] = {**tps[0], "price": round(new_tp1, 8)}
            # Keep later TPs spaced beyond TP1 by original relative gaps when possible
            if len(tps) > 1 and tp1 is not None:
                old_tp1 = float(tp1)
                for i in range(1, len(tps)):
                    old_px = _f(tps[i].get("price"))
                    if old_px is None:
                        continue
                    gap = abs(old_px - old_tp1)
                    if side_u == "LONG":
                        tps[i] = {**tps[i], "price": round(new_tp1 + gap, 8)}
                    else:
                        tps[i] = {**tps[i], "price": round(new_tp1 - gap, 8)}
        adjusted = True
        tp1 = _f(tps[0].get("price"))
        g_rr = gross_rr(entry_f, stop_f, tp1) if tp1 is not None else None
        n_rr = (g_rr - drag) if g_rr is not None and drag is not None else None
        if adjust_note is None:
            adjust_note = "tp1_stretched_to_meet_net_rr"

    partials = partial_tp_risk_profile(entry_f, stop_f, tps)
    # Prefer weighted gross when multi-TP; still gate on TP1 net
    weighted_net = None
    if partials.get("weighted_gross_rr") is not None and drag is not None:
        weighted_net = partials["weighted_gross_rr"] - drag

    liq = liquidity_executable_tps(
        side_u, tps, book=costs.get("book"), notional=notional
    )

    problems: list[str] = []
    if side_u not in {"LONG", "SHORT"}:
        problems.append("no_side")
    if abs(entry_f - stop_f) <= 0:
        problems.append("invalid_stop_distance")
    if g_rr is None:
        problems.append("missing_tp")
    elif g_rr < min_gross_rr:
        problems.append("gross_rr_below_min")
    if n_rr is None:
        problems.append("net_rr_unavailable")
    elif n_rr < min_net_rr:
        problems.append("net_rr_below_min")
    if not liq.get("ok"):
        problems.append("tp_not_liquidity_executable")

    ok = not problems
    return {
        "ok": ok,
        "engine": ENGINE_NAME,
        "side": side_u,
        "entry": entry_f,
        "stop_loss": stop_f,
        "sl_distance": abs(entry_f - stop_f),
        "take_profits": tps,
        "tp1": tp1,
        "gross_rr": round(g_rr, 4) if g_rr is not None else None,
        "net_rr": round(n_rr, 4) if n_rr is not None else None,
        "weighted_gross_rr": partials.get("weighted_gross_rr"),
        "weighted_net_rr": round(weighted_net, 4) if weighted_net is not None else None,
        "min_gross_rr": min_gross_rr,
        "min_net_rr": min_net_rr,
        "costs": {
            **{k: costs[k] for k in (
                "fee_bps_per_side",
                "fee_bps_round_trip",
                "slippage_bps",
                "spread_bps",
                "funding_rate",
                "funding_intervals",
                "funding_bps",
            )},
            "total_cost_bps": round(total_cost_bps, 4),
            "cost_rr_drag": round(drag, 4) if drag is not None else None,
        },
        "partial_tp_risk": partials,
        "liquidity_executable": liq,
        "tp_adjusted": adjusted,
        "adjust_note": adjust_note,
        "problems": problems,
        "primary": problems[0] if problems else None,
        "formula": "RR = |TP-Entry| / |Entry-SL|; Net = Gross - cost_drag",
        "rule": "gate_on_net_rr_not_gross_atr_multiple_alone",
        "note": (
            "TP1=2×ATR alone is not enough — Net RR must clear fees, funding, "
            "slippage, partial remaining risk, and executable liquidity"
        ),
        "fills_invented": False,
    }


def apply_dynamic_rr_to_plan(
    plan: dict[str, Any],
    *,
    entry: float | None = None,
    report: dict[str, Any] | None = None,
    notional: float | None = None,
    atr: float | None = None,
    min_gross_rr: float = MIN_GROSS_RR,
    min_net_rr: float = MIN_NET_RR,
    adjust_tp_to_meet_net: bool = True,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run Dynamic RR on a ScaledPlan dict; return (updated_plan, rr_report)."""
    plan = dict(plan or {})
    side = str(plan.get("side") or (report or {}).get("decision") or "WAIT")
    entry_f = float(entry if entry is not None else (report or {}).get("last_close") or 0)
    stop = float(plan.get("stop_loss") or 0)
    tps = list(plan.get("take_profits") or [])
    rr = run_dynamic_rr_engine(
        side=side,
        entry=entry_f,
        stop=stop,
        take_profits=tps,
        report=report,
        notional=notional,
        atr=atr,
        min_gross_rr=min_gross_rr,
        min_net_rr=min_net_rr,
        adjust_tp_to_meet_net=adjust_tp_to_meet_net,
    )
    if rr.get("take_profits"):
        plan["take_profits"] = rr["take_profits"]
    plan["dynamic_rr"] = {
        "gross_rr": rr.get("gross_rr"),
        "net_rr": rr.get("net_rr"),
        "ok": rr.get("ok"),
        "tp_adjusted": rr.get("tp_adjusted"),
        "primary": rr.get("primary"),
    }
    plan["risk_note"] = (
        f"dynamic_rr_gross_{rr.get('gross_rr')}_net_{rr.get('net_rr')}"
        + ("_adjusted" if rr.get("tp_adjusted") else "")
    )
    return plan, rr
