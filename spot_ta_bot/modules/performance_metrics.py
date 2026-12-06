"""Performance metrics for Admin Panel §3.1 — Binance-real in live mode."""

from __future__ import annotations

import time
from typing import Any

from spot_ta_bot.modules.execution.engine import Portfolio


def _norm_sym(symbol: str | None) -> str:
    return str(symbol or "").replace("/", "").replace("-", "").replace(" ", "").upper()


def _unrealized(portfolio: Portfolio) -> float:
    """Mark-to-market unrealized PnL across the multi-position book."""
    total = 0.0
    positions = getattr(portfolio, "positions", None) or {}
    if positions:
        for key, pos in positions.items():
            mark = float((getattr(portfolio, "mark_prices", {}) or {}).get(key) or 0.0)
            if mark <= 0:
                mark = float(getattr(portfolio, "mark_px", 0.0) or 0.0)
            if mark <= 0:
                continue
            total += (mark - float(pos.entry_px)) * float(pos.qty)
        return total
    pos = portfolio.position
    if not pos:
        return 0.0
    mark = float(portfolio.mark_px or 0.0)
    if mark <= 0:
        return 0.0
    return (mark - float(pos.entry_px)) * float(pos.qty)


def _period_realized(sells: list[dict], *, now: float, window_sec: float) -> float:
    cutoff = now - window_sec
    total = 0.0
    for f in sells:
        ts = float(f.get("ts") or 0.0)
        if ts >= cutoff:
            total += float(f.get("pnl") or 0.0)
    return total


def _profit_factor(sells: list[dict]) -> float | None:
    gains = sum(float(f.get("pnl") or 0.0) for f in sells if float(f.get("pnl") or 0.0) > 0)
    losses = sum(float(f.get("pnl") or 0.0) for f in sells if float(f.get("pnl") or 0.0) < 0)
    if losses == 0:
        return None if gains == 0 else float("inf")
    return gains / abs(losses)


def _max_drawdown_pct(*, starting: float, equity_points: list[float]) -> float:
    if starting <= 0:
        return 0.0
    peak = float(starting)
    max_dd = 0.0
    for eq in equity_points:
        e = float(eq)
        peak = max(peak, e)
        if peak > 0:
            max_dd = max(max_dd, (peak - e) / peak * 100.0)
    return max_dd


def _max_drawdown_from_portfolio(portfolio: Portfolio) -> float:
    """Peak-to-trough drawdown % — ignores absurd local fill books in live."""
    start = float(portfolio.starting_capital_usdt)
    equity = float(portfolio.equity_usdt)
    points = [start]
    # Reconstruct only when fills look sane vs starting capital.
    realized = float(portfolio.realized_pnl_usdt or 0.0)
    if abs(realized) <= max(50.0, abs(start) * 2.0):
        cash = start
        for f in sorted(portfolio.fills, key=lambda x: float(x.get("ts") or 0.0)):
            side = f.get("side")
            px = float(f.get("price") or 0.0)
            qty = float(f.get("qty") or 0.0)
            fee = float(f.get("fee") or 0.0)
            if side == "buy" and px > 0:
                cash -= qty * px + fee
                points.append(cash + qty * px)
            elif side == "sell" and px > 0:
                cash += qty * px - fee
                points.append(cash)
    points.append(equity)
    return _max_drawdown_pct(starting=start, equity_points=points)


def _fifo_match_trades(trades: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], float, float]:
    """Match Binance myTrades FIFO → closed round-trips + open cost basis.

    Returns (closed_lots, open_qty, open_cost_usdt).
    """
    buys: list[list[float]] = []  # [qty_remaining, price, fee_usdt, ts]
    closed: list[dict[str, Any]] = []
    fees_total = 0.0

    def _fee_usdt(t: dict[str, Any], notional: float) -> float:
        commission = float(t.get("commission") or 0.0)
        asset = str(t.get("commissionAsset") or "USDT").upper()
        if asset in {"USDT", "USD", "BUSD", "FDUSD"}:
            return commission
        # Commission taken in base → approximate in quote.
        px = float(t.get("price") or 0.0)
        return commission * px if px > 0 else 0.0

    ordered = sorted(trades, key=lambda t: int(t.get("time") or 0))
    for t in ordered:
        qty = float(t.get("qty") or 0.0)
        px = float(t.get("price") or 0.0)
        if qty <= 0 or px <= 0:
            continue
        notional = qty * px
        fee = _fee_usdt(t, notional)
        fees_total += fee
        ts = float(t.get("time") or 0.0) / 1000.0
        is_buyer = bool(t.get("isBuyer"))
        if is_buyer:
            buys.append([qty, px, fee, ts])
            continue
        # Sell against FIFO buys
        remain = qty
        sell_fee_left = fee
        while remain > 1e-12 and buys:
            bqty, bpx, bfee, bts = buys[0]
            take = min(remain, bqty)
            frac_b = take / bqty if bqty > 0 else 0.0
            frac_s = take / qty if qty > 0 else 0.0
            buy_fee_alloc = bfee * frac_b
            sell_fee_alloc = sell_fee_left * frac_s
            pnl = (px - bpx) * take - buy_fee_alloc - sell_fee_alloc
            closed.append(
                {
                    "side": "sell",
                    "qty": take,
                    "price": px,
                    "entry_px": bpx,
                    "pnl": pnl,
                    "fee": buy_fee_alloc + sell_fee_alloc,
                    "ts": ts,
                    "opened_ts": bts,
                }
            )
            bqty -= take
            remain -= take
            sell_fee_left -= sell_fee_alloc
            if bqty <= 1e-12:
                buys.pop(0)
            else:
                buys[0][0] = bqty
                buys[0][2] = bfee * (1.0 - frac_b)
        # Unmatched sell remainder ignored (short not supported)
    open_qty = sum(b[0] for b in buys)
    open_cost = sum(b[0] * b[1] for b in buys)
    return closed, open_qty, open_cost


def _mid_price(client: Any, symbol: str) -> float:
    try:
        tick = client.best_bid_ask(symbol, force=True)
        bt = tick.get("book_ticker") if isinstance(tick.get("book_ticker"), dict) else tick
        bid = float(bt.get("bidPrice") or bt.get("best_bid") or bt.get("bid") or 0)
        ask = float(bt.get("askPrice") or bt.get("best_ask") or bt.get("ask") or 0)
        if bid > 0 and ask > 0:
            return (bid + ask) / 2.0
        return ask or bid
    except Exception:  # noqa: BLE001
        return 0.0


def performance_from_live_binance(
    *,
    portfolio: Portfolio,
    session_started_at: float | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Wallet-truth performance for live: equity vs session start + FIFO trade PnL."""
    from spot_ta_bot.modules.api_integration.client import SpotApiClient
    from spot_ta_bot.modules.exchange_credentials import fetch_live_spot_balances

    now_ts = float(now if now is not None else time.time())
    start_eq = float(portfolio.starting_capital_usdt or 0.0)
    session_ts = float(session_started_at or now_ts - 7 * 86400.0)

    bal = fetch_live_spot_balances(force=True, quote_asset="USDT", base_asset=None) or {}
    usdt = float(bal.get("usdt_total") or bal.get("quote_total") or 0.0)
    client = SpotApiClient()
    assets = list(bal.get("assets") or [])
    open_mtm = 0.0
    unrealized = 0.0
    closed_all: list[dict[str, Any]] = []
    fees_total = 0.0

    skip = {"USDT", "USD", "BUSD", "FDUSD", "BFUSD", "BNB"}
    for a in assets:
        asset = str(a.get("asset") or "").upper()
        if not asset or asset in skip:
            continue
        qty = float(a.get("total") or 0.0)
        if qty <= 0:
            continue
        sym = f"{asset}USDT"
        mid = _mid_price(client, sym)
        if mid <= 0:
            continue
        open_mtm += qty * mid
        # Cost basis + closed lots from recent trades
        tr = client.query_trades(sym, limit=100, force=True)
        trades = list(tr.get("trades") or []) if tr.get("ok") else []
        # Keep session-relevant window (+ a little lookback for open basis)
        trades = [t for t in trades if float(t.get("time") or 0) / 1000.0 >= (session_ts - 14 * 86400.0)]
        closed, open_qty, open_cost = _fifo_match_trades(trades)
        # Commission fees already inside closed pnl; still sum commissions for fee card
        for t in trades:
            commission = float(t.get("commission") or 0.0)
            asset_c = str(t.get("commissionAsset") or "USDT").upper()
            if asset_c in {"USDT", "USD", "BUSD", "FDUSD"}:
                fees_total += commission
            else:
                px = float(t.get("price") or 0.0)
                fees_total += commission * px if px > 0 else 0.0
        for c in closed:
            if float(c.get("ts") or 0) >= session_ts:
                closed_all.append({**c, "symbol": sym})
        # Unrealized for residual open qty (prefer exchange qty)
        basis_qty = open_qty if open_qty > 0 else qty
        basis_cost = open_cost if open_cost > 0 else (qty * mid)  # flat if unknown
        # Scale cost to actual exchange qty if mismatch
        if open_qty > 1e-12 and abs(open_qty - qty) / max(open_qty, qty) > 0.05:
            basis_cost = open_cost * (qty / open_qty)
            basis_qty = qty
        avg_entry = (basis_cost / basis_qty) if basis_qty > 0 else mid
        unrealized += (mid - avg_entry) * qty

    equity = usdt + open_mtm
    # Wallet total PnL vs session start (true Binance truth — buys do not create fake losses).
    total_pnl = equity - start_eq if start_eq > 0 else unrealized
    realized = total_pnl - unrealized

    # Prefer FIFO closed lots when they reconcile near wallet realized.
    fifo_realized = sum(float(c.get("pnl") or 0.0) for c in closed_all)
    if closed_all and abs(fifo_realized - realized) <= max(5.0, abs(realized) * 0.5 + 1.0):
        realized = fifo_realized
        sells = closed_all
    else:
        # Synthetic sell markers for period windows from wallet-realized attribution
        sells = (
            [{"side": "sell", "pnl": realized, "ts": now_ts, "fee": 0.0}]
            if abs(realized) > 1e-9
            else []
        )

    wins = [f for f in sells if float(f.get("pnl") or 0.0) > 0]
    win_rate = (len(wins) / len(sells)) if sells else 0.0
    pf = _profit_factor(sells)
    if pf is None:
        pf_out: float | None = None
        pf_disp: str | float = "—"
    elif pf == float("inf"):
        pf_out = None
        pf_disp = "∞"
    else:
        pf_out = round(pf, 4)
        pf_disp = pf_out

    # Keep local portfolio quote aligned to free USDT so buy doesn't look like a loss.
    try:
        portfolio.quote_usdt = float(bal.get("usdt_free") or bal.get("quote_free") or usdt)
        # Never let corrupted local realized dominate live UI.
        if abs(float(portfolio.realized_pnl_usdt or 0.0)) > max(50.0, abs(start_eq) * 2.0):
            portfolio.realized_pnl_usdt = float(realized)
            portfolio.fees_usdt = float(fees_total)
    except Exception:  # noqa: BLE001
        pass

    return {
        "total_realized_net_pnl_usdt": round(float(realized), 4),
        "unrealized_pnl_usdt": round(float(unrealized), 4),
        "daily_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=86400.0), 4),
        "weekly_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=7 * 86400.0), 4),
        "monthly_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=30 * 86400.0), 4),
        "total_trading_fees_usdt": round(float(fees_total), 4),
        "win_rate": round(win_rate, 4),
        "win_rate_pct": round(win_rate * 100.0, 2),
        "profit_factor": pf_out,
        "profit_factor_display": pf_disp,
        "maximum_drawdown_pct": round(
            _max_drawdown_pct(starting=start_eq, equity_points=[start_eq, equity]),
            4,
        ),
        "currency": "USDT",
        "closed_trades": len(sells),
        "winning_trades": len(wins),
        "equity_usdt": round(equity, 4),
        "starting_equity_usdt": round(start_eq, 4),
        "wallet_pnl_usdt": round(total_pnl, 4),
        "balance_source": "binance_live",
        "note": "live: Binance wallet equity + FIFO myTrades; buys do not count as realized loss",
    }


def performance_from_portfolio(portfolio: Portfolio, *, now: float | None = None) -> dict[str, Any]:
    now_ts = float(now if now is not None else time.time())
    # Live: always prefer Binance-truth metrics.
    if str(getattr(portfolio, "trading_mode", "") or "").lower() == "live":
        pass  # portfolio itself has no trading_mode; caller chooses
    sells = [f for f in portfolio.fills if f.get("side") == "sell"]
    # Guard: corrupt local books (cross-pair entry contamination) produce absurd PnL.
    start = float(portfolio.starting_capital_usdt or 0.0)
    local_realized = float(portfolio.realized_pnl_usdt or 0.0)
    if abs(local_realized) > max(50.0, abs(start) * 2.0) and start > 0:
        # Fall back to equity delta so UI never shows fake thousands.
        eq = float(portfolio.equity_usdt)
        u = _unrealized(portfolio)
        local_realized = (eq - start) - u
        sells = (
            [{"side": "sell", "pnl": local_realized, "ts": now_ts}]
            if abs(local_realized) > 1e-9
            else []
        )
    wins = [f for f in sells if float(f.get("pnl") or 0.0) > 0]
    win_rate = (len(wins) / len(sells)) if sells else 0.0
    pf = _profit_factor(sells)
    if pf is None:
        pf_out: float | None = None
        pf_disp: str | float = "—"
    elif pf == float("inf"):
        pf_out = None
        pf_disp = "∞"
    else:
        pf_out = round(pf, 4)
        pf_disp = pf_out
    return {
        "total_realized_net_pnl_usdt": round(local_realized, 4),
        "unrealized_pnl_usdt": round(_unrealized(portfolio), 4),
        "daily_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=86400.0), 4),
        "weekly_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=7 * 86400.0), 4),
        "monthly_pnl_usdt": round(_period_realized(sells, now=now_ts, window_sec=30 * 86400.0), 4),
        "total_trading_fees_usdt": round(float(portfolio.fees_usdt), 4),
        "win_rate": round(win_rate, 4),
        "win_rate_pct": round(win_rate * 100.0, 2),
        "profit_factor": pf_out,
        "profit_factor_display": pf_disp,
        "maximum_drawdown_pct": round(_max_drawdown_from_portfolio(portfolio), 4),
        "currency": "USDT",
        "closed_trades": len(sells),
        "winning_trades": len(wins),
        "note": "daily/weekly/monthly = realized PnL of closes in window",
    }


def performance_from_status(st: dict[str, Any]) -> dict[str, Any]:
    if isinstance(st.get("performance"), dict) and "total_realized_net_pnl_usdt" in st["performance"]:
        return dict(st["performance"])
    analytics = st.get("analytics") or {}
    pnl = ((st.get("portfolio_pnl") or {}).get("pnl")) or analytics
    wr = float(pnl.get("win_rate") or 0.0)
    return {
        "total_realized_net_pnl_usdt": round(float(pnl.get("realized_net_profit_usdt") or 0.0), 4),
        "unrealized_pnl_usdt": round(float(pnl.get("unrealized_pnl_usdt") or 0.0), 4),
        "daily_pnl_usdt": round(float(pnl.get("daily_pnl_usdt") or 0.0), 4),
        "weekly_pnl_usdt": round(float(pnl.get("weekly_pnl_usdt") or 0.0), 4),
        "monthly_pnl_usdt": round(float(pnl.get("monthly_pnl_usdt") or 0.0), 4),
        "total_trading_fees_usdt": round(float(pnl.get("fees_usdt") or 0.0), 4),
        "win_rate": round(wr, 4),
        "win_rate_pct": round(wr * 100.0, 2),
        "profit_factor": pnl.get("profit_factor"),
        "profit_factor_display": pnl.get("profit_factor_display", "—"),
        "maximum_drawdown_pct": round(float(pnl.get("maximum_drawdown_pct") or 0.0), 4),
        "currency": "USDT",
        "closed_trades": int(pnl.get("round_trips") or 0),
        "winning_trades": int(pnl.get("winning_trades") or 0),
    }
