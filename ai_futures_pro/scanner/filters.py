"""Step 5.1 — Market-Wide Scanner filters.

Eligible futures pairs → 10 filters → Top 5–10 coins.
"""

from __future__ import annotations

from typing import Any


FILTER_NAMES = [
    "minimum_trading_volume",
    "minimum_order_book_liquidity",
    "spread_limit",
    "abnormal_volatility",
    "market_trend",
    "funding_rate_risk",
    "oi_movement",
    "technical_setup",
    "multi_timeframe_agreement",
    "risk_reward_availability",
]

# Defaults tuned for small live pilot (~$500) on mid-cap USDT-M
DEFAULTS = {
    "min_quote_volume_usdt": 1_000_000.0,
    # Top-of-book depth — 25k blocked most high-score alts on thin books;
    # pilot notionals are ~$10–50 so ~2k depth is enough for entry fill quality.
    "min_book_notional_usdt": 2_000.0,
    "max_spread_bps": 12.0,
    "max_atr_pct": 6.0,  # 15m ATR / price * 100
    "min_atr_pct": 0.08,
    "max_abs_funding": 0.0015,  # very crowded
    "min_soft_passes": 4,  # of soft filters 5–10
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _atr_pct(report: dict[str, Any], last_close: float) -> float | None:
    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    ind = tech.get("indicators") or {}
    atr = ind.get("atr14")
    if atr is None:
        atr = (report.get("volatility") or {}).get("atr")
    if atr is None or last_close <= 0:
        return None
    return abs(_f(atr)) / last_close * 100.0


def evaluate_pair_filters(
    *,
    symbol: str,
    quote_volume: float | None = None,
    last_close: float | None = None,
    order_book: dict[str, Any] | None = None,
    report: dict[str, Any] | None = None,
    futures_intel: dict[str, Any] | None = None,
    plan: dict[str, Any] | None = None,
    risk: dict[str, Any] | None = None,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run the 10 Step-5.1 filters for one pair."""
    cfg = {**DEFAULTS, **(cfg or {})}
    report = report or {}
    futures_intel = futures_intel or report.get("futures_intel") or {}
    order_book = order_book or futures_intel.get("order_book") or (
        (report.get("layers") or {}).get("futures_intel") or {}
    ).get("order_book")
    last_close = _f(last_close or report.get("last_close"))
    quote_volume = _f(quote_volume)
    decision = report.get("decision") or "WAIT"
    results: dict[str, dict[str, Any]] = {}

    # 1) Minimum Trading Volume (hard)
    vol_ok = quote_volume >= _f(cfg["min_quote_volume_usdt"])
    results["minimum_trading_volume"] = {
        "ok": vol_ok,
        "hard": True,
        "value": quote_volume,
        "threshold": cfg["min_quote_volume_usdt"],
        "detail": f"quote_volume={quote_volume:.0f}",
    }

    # 2) Minimum Order Book Liquidity (hard when book present; soft-fail if missing on deep)
    book = order_book or {}
    bid_n = _f(book.get("bid_notional_top"))
    ask_n = _f(book.get("ask_notional_top"))
    book_total = bid_n + ask_n
    book_present = book.get("best_bid") is not None
    if not book_present:
        results["minimum_order_book_liquidity"] = {
            "ok": True,
            "hard": False,
            "evaluated": False,
            "value": None,
            "threshold": cfg["min_book_notional_usdt"],
            "detail": "book_deferred",
        }
    else:
        book_ok = book_total >= _f(cfg["min_book_notional_usdt"])
        results["minimum_order_book_liquidity"] = {
            "ok": book_ok,
            "hard": True,
            "evaluated": True,
            "value": book_total,
            "threshold": cfg["min_book_notional_usdt"],
            "detail": f"top_notional={book_total:.0f}",
        }

    # 3) Spread Limit (hard when measured)
    spread_bps = book.get("spread_bps")
    if spread_bps is None:
        results["spread_limit"] = {
            "ok": True,
            "hard": False,
            "evaluated": False,
            "value": None,
            "threshold": cfg["max_spread_bps"],
            "detail": "spread_deferred",
        }
    else:
        spread_ok = _f(spread_bps) <= _f(cfg["max_spread_bps"])
        results["spread_limit"] = {
            "ok": spread_ok,
            "hard": True,
            "evaluated": True,
            "value": spread_bps,
            "threshold": cfg["max_spread_bps"],
            "detail": f"spread_bps={spread_bps}",
        }

    # 4) Abnormal Volatility (hard when ATR known)
    atr_pct = _atr_pct(report, last_close)
    if atr_pct is None:
        results["abnormal_volatility"] = {
            "ok": True,
            "hard": False,
            "evaluated": False,
            "value": None,
            "threshold": {"min": cfg["min_atr_pct"], "max": cfg["max_atr_pct"]},
            "detail": "atr_deferred",
        }
        vola_ok = True
    else:
        vola_ok = _f(cfg["min_atr_pct"]) <= atr_pct <= _f(cfg["max_atr_pct"])
        results["abnormal_volatility"] = {
            "ok": vola_ok,
            "hard": True,
            "evaluated": True,
            "value": atr_pct,
            "threshold": {"min": cfg["min_atr_pct"], "max": cfg["max_atr_pct"]},
            "detail": f"atr_pct={atr_pct:.3f}",
        }

    # 5) Market Trend (soft)
    structure = (
        report.get("market_structure")
        or report.get("structure")
        or ((report.get("layers") or {}).get("price_action") or {}).get("structure")
        or {}
    )
    bias = (structure.get("bias") or "unknown").lower()
    if bias in {"unknown", ""}:
        results["market_trend"] = {
            "ok": True,
            "hard": False,
            "evaluated": False,
            "value": bias,
            "detail": "trend_deferred",
        }
    else:
        trend_ok = bias in {"bullish", "bearish", "range"}
        if decision == "LONG" and bias == "bearish":
            trend_ok = False
        if decision == "SHORT" and bias == "bullish":
            trend_ok = False
        results["market_trend"] = {
            "ok": trend_ok,
            "hard": False,
            "evaluated": True,
            "value": bias,
            "detail": f"bias={bias} decision={decision}",
        }

    # 6) Funding Rate Risk (soft; hard if extreme absolute)
    funding = futures_intel.get("funding") or {}
    fr = funding.get("last_funding_rate")
    if fr is None and isinstance(futures_intel.get("fields"), dict):
        fr = (futures_intel["fields"].get("funding_rate") or {}).get("last_funding_rate")
    fr = _f(fr) if fr is not None else None
    fund_ok = True
    fund_hard = False
    if fr is not None:
        if abs(fr) >= _f(cfg["max_abs_funding"]):
            fund_ok = False
            fund_hard = True
        # Fighting crowded side
        if decision == "LONG" and fr >= 0.0005:
            fund_ok = False
        if decision == "SHORT" and fr <= -0.0005:
            fund_ok = False
    if fr is None:
        results["funding_rate_risk"] = {
            "ok": True,
            "hard": False,
            "evaluated": False,
            "value": None,
            "threshold": cfg["max_abs_funding"],
            "detail": "funding_deferred",
        }
    else:
        results["funding_rate_risk"] = {
            "ok": fund_ok,
            "hard": fund_hard,
            "evaluated": True,
            "value": fr,
            "threshold": cfg["max_abs_funding"],
            "detail": f"funding={fr}",
        }

    # 7) OI Movement (soft; deferred until futures intel)
    oi = futures_intel.get("oi") or {}
    oi_dir = oi.get("direction") or (futures_intel.get("fields") or {}).get(
        "oi_change", {}
    ).get("direction")
    if not oi_dir or oi_dir == "unknown":
        results["oi_movement"] = {
            "ok": True,
            "hard": False,
            "evaluated": False,
            "value": oi_dir,
            "detail": "oi_deferred",
        }
    else:
        oi_ok = oi_dir in {"increasing", "decreasing", "flat"}
        results["oi_movement"] = {
            "ok": oi_ok,
            "hard": False,
            "evaluated": True,
            "value": oi_dir,
            "detail": f"oi_dir={oi_dir}",
        }

    # 8) Technical Setup (soft → hard for watchlist inclusion of WAIT-only weak)
    confs = report.get("confirmations") or []
    conf_ok_n = sum(1 for c in confs if c.get("ok"))
    tech = report.get("technical") or (report.get("layers") or {}).get("technical") or {}
    tech_bias = (tech.get("tech_score") or {}).get("bias")
    setup_ok = decision in {"LONG", "SHORT"} or conf_ok_n >= 2 or tech_bias in {"bull", "bear"}
    results["technical_setup"] = {
        "ok": setup_ok,
        "hard": False,
        "value": {"decision": decision, "conf_ok": conf_ok_n, "tech_bias": tech_bias},
        "detail": f"decision={decision} conf_ok={conf_ok_n}",
    }

    # 9) Multi-Timeframe Agreement (soft; counter_trend hard reject; unknown deferred)
    mtf = report.get("multi_timeframe") or (report.get("layers") or {}).get(
        "multi_timeframe"
    ) or {}
    alignment = (mtf.get("classification") or {}).get("alignment") or "unknown"
    if alignment in {"unknown", "no_setup", None}:
        # Light pass / no MTF stack yet — do not hard-fail the pair
        results["multi_timeframe_agreement"] = {
            "ok": True,
            "hard": False,
            "evaluated": False,
            "value": alignment,
            "detail": "mtf_deferred",
        }
    else:
        mtf_ok = alignment in {"aligned_trend", "partial_align"}
        mtf_hard = alignment == "counter_trend"
        if mtf_hard:
            mtf_ok = False
        results["multi_timeframe_agreement"] = {
            "ok": mtf_ok,
            "hard": mtf_hard,
            "evaluated": True,
            "value": alignment,
            "detail": f"alignment={alignment}",
        }

    # 10) Risk/Reward Availability (soft; hard if risk explicitly disallows)
    rr = None
    if risk and risk.get("reward_risk_tp1") is not None:
        rr = _f(risk.get("reward_risk_tp1"))
    elif plan and plan.get("take_profits") and plan.get("stop_loss") and last_close:
        tp1 = _f((plan["take_profits"][0] or {}).get("price"))
        sl = _f(plan.get("stop_loss"))
        if abs(last_close - sl) > 0:
            rr = abs(tp1 - last_close) / abs(last_close - sl)
    # ATR proxy opportunity when no plan yet
    if rr is None and atr_pct is not None and atr_pct > 0:
        # assume ~1.5R target if ATR room exists and not abnormal
        rr = 1.5 if vola_ok else 0.8
    rr_ok = rr is not None and rr >= 1.2
    if risk and risk.get("allowed") is False:
        rr_ok = False
    results["risk_reward_availability"] = {
        "ok": rr_ok,
        "hard": bool(risk and risk.get("allowed") is False),
        "value": rr,
        "threshold": 1.2,
        "detail": "rr_unknown" if rr is None else f"rr={rr:.3f}",
    }

    hard_fail = [k for k, v in results.items() if v.get("hard") and not v.get("ok")]
    # Soft filters that were actually evaluated (skip deferred light-pass fields)
    soft_keys = [
        k
        for k, v in results.items()
        if not v.get("hard") and v.get("evaluated", True) is not False
    ]
    soft_pass = sum(1 for k in soft_keys if results[k].get("ok"))
    soft_needed = min(int(cfg["min_soft_passes"]), max(1, len(soft_keys)))
    soft_ok = soft_pass >= soft_needed if soft_keys else not hard_fail
    passed = (not hard_fail) and soft_ok

    return {
        "step": "5.1",
        "symbol": symbol,
        "filters": results,
        "filter_order": FILTER_NAMES,
        "hard_failed": hard_fail,
        "soft_passed": soft_pass,
        "soft_needed": soft_needed,
        "passed": passed,
        "score_boost": soft_pass * 1.5 + (2.0 if passed else 0.0),
        "rule": "market_wide_ten_filters_then_top_5_10",
    }


def summarize_filter_board(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate filter pass counts for scan meta."""
    counts = {name: 0 for name in FILTER_NAMES}
    passed_n = 0
    for row in rows:
        fr = row.get("market_filters") or {}
        if fr.get("passed"):
            passed_n += 1
        for name, detail in (fr.get("filters") or {}).items():
            if detail.get("ok"):
                counts[name] = counts.get(name, 0) + 1
    return {
        "pairs_evaluated": len(rows),
        "pairs_passed": passed_n,
        "per_filter_ok_counts": counts,
    }
