"""Account Overview metrics for Admin Panel §3.1 Main Dashboard."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.execution.engine import Portfolio


def account_overview_from_portfolio(portfolio: Portfolio) -> dict[str, Any]:
    """Build PRD §3.1 Account Overview from the live portfolio ledger."""
    fills = list(portfolio.fills)
    buys = [f for f in fills if f.get("side") == "buy"]
    sells = [f for f in fills if f.get("side") == "sell"]
    positions = getattr(portfolio, "positions", None) or {}
    locked = 0.0
    active_positions = 0
    if positions:
        active_positions = len(positions)
        marks = getattr(portfolio, "mark_prices", None) or {}
        for key, pos in positions.items():
            mid = float(marks.get(key) or 0.0)
            if mid <= 0:
                mid = float(getattr(portfolio, "mark_px", 0.0) or 0.0)
            locked += float(pos.qty) * mid if mid > 0 else float(pos.size_usdt or 0.0)
    else:
        pos = portfolio.position
        mark = float(portfolio.mark_px or 0.0)
        if pos is not None:
            active_positions = 1
            locked = float(pos.qty) * mark if mark > 0 else float(pos.size_usdt)
    available = float(portfolio.quote_usdt)
    equity = float(portfolio.equity_usdt)
    initial = float(portfolio.starting_capital_usdt)
    return {
        "initial_capital_usdt": round(initial, 4),
        "current_simulated_equity_usdt": round(equity, 4),
        "available_balance_usdt": round(available, 4),
        "locked_balance_usdt": round(locked, 4),
        "active_positions": active_positions,
        "total_trades": len(sells),  # closed round-trips
        "total_buy_orders": len(buys),
        "total_sell_orders": len(sells),
        "currency": "USDT",
        "spot_only": True,
        "balance_source": "simulation",
    }


def account_overview_from_status(st: dict[str, Any]) -> dict[str, Any]:
    """Derive Account Overview from persisted status JSON (admin-side)."""
    if isinstance(st.get("account_overview"), dict) and st["account_overview"].get("initial_capital_usdt") is not None:
        base = dict(st["account_overview"])
    else:
        capital = st.get("capital") or {}
        analytics = st.get("analytics") or {}
        pnl_block = ((st.get("portfolio_pnl") or {}).get("pnl")) or analytics
        open_pos = pnl_block.get("open_position") or analytics.get("open_position")
        equity = float(capital.get("equity_usdt") or pnl_block.get("equity_usdt") or 0.0)
        available = float(capital.get("quote_usdt") or capital.get("available_balance_usdt") or 0.0)
        initial = float(
            capital.get("starting_usdt")
            or st.get("simulation_capital_usdt")
            or pnl_block.get("starting_capital_usdt")
            or 0.0
        )
        locked = float(capital.get("locked_balance_usdt") or 0.0)
        active = int(capital.get("active_positions") or 0)
        if open_pos:
            active = max(active, 1)
            if locked <= 0:
                qty = float(open_pos.get("qty") or 0.0)
                px = float(st.get("price") or open_pos.get("entry_px") or 0.0)
                locked = qty * px
        buys = int(capital.get("total_buy_orders") or 0)
        sells = int(
            capital.get("total_sell_orders") or capital.get("total_trades") or pnl_block.get("round_trips") or 0
        )
        trades = int(capital.get("total_trades") or sells)
        fill_count = int(pnl_block.get("fill_count") or 0)
        if buys == 0 and fill_count:
            buys = max(0, fill_count - sells)
        base = {
            "initial_capital_usdt": round(initial, 4),
            "current_simulated_equity_usdt": round(equity, 4),
            "available_balance_usdt": round(available, 4),
            "locked_balance_usdt": round(locked, 4),
            "active_positions": active,
            "total_trades": trades,
            "total_buy_orders": buys,
            "total_sell_orders": sells,
            "currency": "USDT",
            "spot_only": True,
            "balance_source": "simulation",
        }

    base.setdefault("balance_source", "simulation")
    # Prefer fresher live snapshot already on status if present.
    live = st.get("live_binance") if isinstance(st.get("live_binance"), dict) else None
    if live and live.get("ok"):
        return merge_live_binance_overview(base, live, price=st.get("price"), symbol=st.get("symbol"))
    return base


_STABLE_ASSETS = frozenset({"USDT", "USD", "BUSD", "FDUSD", "BFUSD", "USDC", "TUSD", "DAI"})


def merge_live_binance_overview(
    sim_overview: dict[str, Any],
    live: dict[str, Any],
    *,
    price: Any = None,
    symbol: str | None = None,
    asset_mids: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Overlay Binance spot balances onto Account Overview (display only; orders stay gated).

    Equity = all free+locked USDT + MTM of every non-stable asset we can price.
    Auto-buy reducing free USDT must not look like a loss when the bought coin is valued.
    """
    out = dict(sim_overview)
    if not live.get("ok"):
        out["balance_source"] = "simulation"
        out["live_binance_error"] = live.get("error")
        return out

    usdt_free = float(live.get("usdt_free") or live.get("quote_free") or 0.0)
    usdt_locked = float(live.get("usdt_locked") or live.get("quote_locked") or 0.0)
    usdt_total = float(live.get("usdt_total") or live.get("quote_total") or (usdt_free + usdt_locked))
    base_total = float(live.get("base_total") or 0.0)
    base_asset = str(live.get("base_asset") or "").upper()
    try:
        px = float(price) if price is not None else 0.0
    except (TypeError, ValueError):
        px = 0.0
    if not base_asset and symbol:
        base_asset = str(symbol).split("/")[0].replace("-", "").upper()
        if base_asset.endswith("USDT") and "/" not in str(symbol):
            base_asset = base_asset[:-4]

    mids = {str(k).upper(): float(v) for k, v in (asset_mids or {}).items() if float(v) > 0}
    if base_asset and px > 0:
        mids.setdefault(base_asset, px)

    holdings_value = 0.0
    priced_assets = 0
    for row in live.get("assets") or []:
        if not isinstance(row, dict):
            continue
        asset = str(row.get("asset") or "").upper()
        if not asset or asset in _STABLE_ASSETS:
            continue
        qty = float(row.get("total") or 0.0)
        if qty <= 0:
            continue
        mid = float(mids.get(asset) or 0.0)
        if mid <= 0 and asset == base_asset and px > 0:
            mid = px
        if mid <= 0:
            continue
        holdings_value += qty * mid
        priced_assets += 1

    # Fallback when assets list empty/missing prices: legacy single-base valuation.
    if holdings_value <= 0 and base_total > 0 and px > 0:
        holdings_value = base_total * px
        priced_assets = 1

    equity = usdt_total + holdings_value

    out["balance_source"] = "binance_live"
    out["available_balance_usdt"] = round(usdt_free, 4)
    out["locked_balance_usdt"] = round(usdt_locked, 4)
    out["current_simulated_equity_usdt"] = round(equity, 4)  # field name kept for API compat
    out["current_equity_usdt"] = round(equity, 4)
    out["binance_usdt_total"] = round(usdt_total, 4)
    out["binance_holdings_usdt"] = round(holdings_value, 4)
    out["binance_priced_assets"] = priced_assets
    out["binance_base_total"] = round(base_total, 8)
    out["binance_base_asset"] = live.get("base_asset") or base_asset or None
    out["binance_non_zero_assets"] = live.get("non_zero_asset_count")
    out["binance_assets"] = live.get("assets") or []
    out["binance_fetched_at"] = live.get("fetched_at")
    out["binance_can_trade"] = live.get("can_trade")
    out["live_orders_not_implied"] = True
    out["simulation_available_balance_usdt"] = sim_overview.get("available_balance_usdt")
    out["simulation_equity_usdt"] = sim_overview.get("current_simulated_equity_usdt")
    out["currency"] = "USDT"
    out["spot_only"] = True
    if symbol:
        out["symbol"] = symbol
    return out
