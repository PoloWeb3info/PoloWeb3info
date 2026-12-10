"""Step 4.1 — Futures Data Collection helpers (pure transforms)."""

from __future__ import annotations

from typing import Any


FIELD_MEANINGS: dict[str, str] = {
    "open_interest": "নতুন Position তৈরি হচ্ছে কি না / whether new positions are opening",
    "oi_change": "Position বৃদ্ধি/হ্রাস / OI increase or decrease",
    "funding_rate": "Long/Short Position Imbalance",
    "long_short_ratio": "Market Positioning",
    "liquidations": "Liquidation Activity",
    "taker_buy_sell": "Aggressive Buyer/Seller",
    "cvd": "Cumulative Volume Delta",
    "order_book": "Bid/Ask Liquidity",
    "basis": "Futures বনাম Spot Price / futures vs spot",
}


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def summarize_oi(
    current: dict[str, Any] | None,
    hist: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    oi_now = _f((current or {}).get("openInterest"))
    hist = hist or []
    prev = None
    if len(hist) >= 2:
        prev = _f(hist[-2].get("sumOpenInterest") or hist[-2].get("openInterest"))
    elif len(hist) == 1 and oi_now:
        prev = _f(hist[-1].get("sumOpenInterest") or hist[-1].get("openInterest"))
    # Prefer hist last vs previous when current missing
    if oi_now <= 0 and hist:
        oi_now = _f(hist[-1].get("sumOpenInterest") or hist[-1].get("openInterest"))
        if len(hist) >= 2:
            prev = _f(hist[-2].get("sumOpenInterest") or hist[-2].get("openInterest"))

    change = None
    change_pct = None
    if prev and prev > 0 and oi_now > 0:
        change = oi_now - prev
        change_pct = (change / prev) * 100.0

    if change is None:
        direction = "unknown"
    elif change > 0:
        direction = "increasing"
    elif change < 0:
        direction = "decreasing"
    else:
        direction = "flat"

    return {
        "open_interest": oi_now,
        "oi_prev": prev,
        "oi_change": change,
        "oi_change_pct": round(change_pct, 4) if change_pct is not None else None,
        "direction": direction,
        "new_positions": direction == "increasing",
        "hist_points": len(hist),
        "meaning": FIELD_MEANINGS["open_interest"],
        "oi_change_meaning": FIELD_MEANINGS["oi_change"],
    }


def summarize_funding(prem: dict[str, Any] | None, hist: list[dict[str, Any]] | None) -> dict[str, Any]:
    prem = prem or {}
    rate = _f(prem.get("lastFundingRate"))
    mark = _f(prem.get("markPrice"))
    index = _f(prem.get("indexPrice"))
    hist = hist or []
    hist_rates = [_f(x.get("fundingRate")) for x in hist[-8:]]
    avg = sum(hist_rates) / len(hist_rates) if hist_rates else None
    if rate > 0.0001:
        imbalance = "longs_pay_shorts"
    elif rate < -0.0001:
        imbalance = "shorts_pay_longs"
    else:
        imbalance = "balanced"
    return {
        "last_funding_rate": rate,
        "last_funding_rate_pct": round(rate * 100, 6),
        "next_funding_time": prem.get("nextFundingTime"),
        "mark_price": mark,
        "index_price": index,
        "avg_recent_funding": avg,
        "imbalance": imbalance,
        "meaning": FIELD_MEANINGS["funding_rate"],
    }


def summarize_long_short(
    global_rows: list[dict[str, Any]] | None,
    top_acct: list[dict[str, Any]] | None,
    top_pos: list[dict[str, Any]] | None,
) -> dict[str, Any]:
    def _last_ratio(rows: list[dict[str, Any]] | None) -> dict[str, Any] | None:
        if not rows:
            return None
        row = rows[-1]
        ratio = _f(row.get("longShortRatio"))
        long_acct = _f(row.get("longAccount"), default=_f(row.get("longPosition")))
        short_acct = _f(row.get("shortAccount"), default=_f(row.get("shortPosition")))
        return {
            "long_short_ratio": ratio,
            "long_pct": long_acct,
            "short_pct": short_acct,
            "timestamp": row.get("timestamp"),
        }

    g = _last_ratio(global_rows)
    ta = _last_ratio(top_acct)
    tp = _last_ratio(top_pos)
    primary = g or ta or tp
    bias = "neutral"
    if primary and primary.get("long_short_ratio"):
        r = primary["long_short_ratio"]
        if r >= 1.15:
            bias = "long_heavy"
        elif r <= 0.87:
            bias = "short_heavy"
    return {
        "global": g,
        "top_accounts": ta,
        "top_positions": tp,
        "bias": bias,
        "meaning": FIELD_MEANINGS["long_short_ratio"],
    }


def summarize_taker(rows: list[dict[str, Any]] | None) -> dict[str, Any]:
    rows = rows or []
    if not rows:
        return {
            "status": "empty",
            "meaning": FIELD_MEANINGS["taker_buy_sell"],
        }
    last = rows[-1]
    buy_vol = _f(last.get("buyVol"))
    sell_vol = _f(last.get("sellVol"))
    ratio = _f(last.get("buySellRatio"))
    if ratio <= 0 and sell_vol > 0:
        ratio = buy_vol / sell_vol
    if ratio > 1.05:
        aggressor = "buyers"
    elif ratio < 0.95:
        aggressor = "sellers"
    else:
        aggressor = "balanced"
    return {
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "buy_sell_ratio": ratio,
        "aggressor": aggressor,
        "timestamp": last.get("timestamp"),
        "meaning": FIELD_MEANINGS["taker_buy_sell"],
    }


def summarize_cvd_from_agg(trades: list[dict[str, Any]] | None) -> dict[str, Any]:
    """isBuyerMaker True → seller aggressive; False → buyer aggressive."""
    trades = trades or []
    if not trades:
        return {"status": "empty", "meaning": FIELD_MEANINGS["cvd"]}
    cvd = 0.0
    buy_qty = 0.0
    sell_qty = 0.0
    for t in trades:
        qty = _f(t.get("q") or t.get("qty"))
        # Binance aggTrade: m = isBuyerMaker
        buyer_maker = bool(t.get("m"))
        if buyer_maker:
            sell_qty += qty
            cvd -= qty
        else:
            buy_qty += qty
            cvd += qty
    return {
        "cvd": round(cvd, 6),
        "buy_qty": round(buy_qty, 6),
        "sell_qty": round(sell_qty, 6),
        "trade_count": len(trades),
        "bias": "buy" if cvd > 0 else ("sell" if cvd < 0 else "flat"),
        "source": "aggTrades_rest",
        "meaning": FIELD_MEANINGS["cvd"],
    }


def summarize_order_book(depth: dict[str, Any] | None, levels: int = 10) -> dict[str, Any]:
    depth = depth or {}
    bids = depth.get("bids") or []
    asks = depth.get("asks") or []
    bid_notional = 0.0
    ask_notional = 0.0
    for px, qty, *_ in bids[:levels]:
        bid_notional += _f(px) * _f(qty)
    for px, qty, *_ in asks[:levels]:
        ask_notional += _f(px) * _f(qty)
    total = bid_notional + ask_notional
    imbalance = (bid_notional - ask_notional) / total if total > 0 else 0.0
    best_bid = _f(bids[0][0]) if bids else None
    best_ask = _f(asks[0][0]) if asks else None
    spread = (best_ask - best_bid) if best_bid and best_ask else None
    mid = ((best_bid + best_ask) / 2.0) if best_bid and best_ask else None
    spread_bps = (spread / mid * 10_000) if spread and mid else None
    if imbalance > 0.08:
        side = "bid_heavy"
    elif imbalance < -0.08:
        side = "ask_heavy"
    else:
        side = "balanced"
    return {
        "best_bid": best_bid,
        "best_ask": best_ask,
        "spread": spread,
        "spread_bps": round(spread_bps, 3) if spread_bps is not None else None,
        "bid_notional_top": round(bid_notional, 4),
        "ask_notional_top": round(ask_notional, 4),
        "imbalance": round(imbalance, 4),
        "side": side,
        "levels": levels,
        "meaning": FIELD_MEANINGS["order_book"],
    }


def summarize_basis(
    mark: float | None,
    index: float | None,
    spot: float | None,
) -> dict[str, Any]:
    mark = mark or 0.0
    index = index or 0.0
    spot = spot or 0.0
    ref = spot or index
    basis = (mark - ref) if mark and ref else None
    basis_pct = (basis / ref * 100.0) if basis is not None and ref else None
    if basis_pct is None:
        regime = "unknown"
    elif basis_pct > 0.05:
        regime = "contango"
    elif basis_pct < -0.05:
        regime = "backwardation"
    else:
        regime = "flat"
    return {
        "mark_price": mark or None,
        "index_price": index or None,
        "spot_price": spot or None,
        "basis": round(basis, 6) if basis is not None else None,
        "basis_pct": round(basis_pct, 6) if basis_pct is not None else None,
        "regime": regime,
        "meaning": FIELD_MEANINGS["basis"],
    }


def summarize_liquidations(
    *,
    coinglass: dict[str, Any] | None = None,
    force_orders: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Public REST has no reliable force-order history; WS/CoinGlass enrich later."""
    force_orders = force_orders or []
    if force_orders:
        buy_liq = sum(_f(x.get("qty")) for x in force_orders if str(x.get("side", "")).upper() == "BUY")
        sell_liq = sum(_f(x.get("qty")) for x in force_orders if str(x.get("side", "")).upper() == "SELL")
        return {
            "status": "ok",
            "count": len(force_orders),
            "buy_liquidation_qty": buy_liq,
            "sell_liquidation_qty": sell_liq,
            "activity": "elevated" if len(force_orders) >= 5 else "quiet",
            "source": "force_orders",
            "meaning": FIELD_MEANINGS["liquidations"],
        }
    # Paid CoinGlass never used; ignore unused/stub policy placeholders
    if coinglass and coinglass.get("status") not in {
        None,
        "stub",
        "key_present_not_wired",
        "unused_free_policy",
    }:
        return {
            "status": "coinglass",
            "payload": coinglass,
            "meaning": FIELD_MEANINGS["liquidations"],
        }
    return {
        "status": "waiting_force_order_prints",
        "count": 0,
        "activity": "unknown",
        "note": (
            "Free Binance @forceOrder WS connected — waiting for live liquidation prints "
            "(no paid CoinGlass)"
        ),
        "source": "binance_forceOrder_ws",
        "meaning": FIELD_MEANINGS["liquidations"],
    }
