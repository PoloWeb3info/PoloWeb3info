"""Admin Panel §3.1 — Main Dashboard (Account Overview + Performance + System Status)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.account_overview import (
    account_overview_from_status,
    merge_live_binance_overview,
)
from spot_ta_bot.modules.exchange_credentials import credentials_present, fetch_live_spot_balances
from spot_ta_bot.modules.performance_metrics import performance_from_status
from spot_ta_bot.modules.system_status import system_status_from_status
from spot_ta_bot.security import security_state

router = APIRouter(prefix="/api/admin/dashboard", tags=["Admin: Dashboard"])


def _base_asset_from_symbol(symbol: str | None) -> str | None:
    if not symbol:
        return None
    s = symbol.replace("-", "/").upper()
    if "/" in s:
        return s.split("/", 1)[0]
    if s.endswith("USDT") and len(s) > 4:
        return s[:-4]
    return None


@router.get("/")
async def dashboard(_: None = Depends(require_admin)) -> dict:
    st = current_status()
    overview = account_overview_from_status(st)
    live_snap = None
    symbol = st.get("symbol") or "BTC/USDT"
    if credentials_present():
        live_snap = fetch_live_spot_balances(
            force=False,
            quote_asset="USDT",
            base_asset=_base_asset_from_symbol(str(symbol)),
        )
        overview = merge_live_binance_overview(
            overview,
            live_snap,
            price=st.get("price"),
            symbol=str(symbol),
        )

    performance = performance_from_status(st)
    system_status = system_status_from_status(st)
    sec = security_state()
    balance_source = overview.get("balance_source") or "simulation"
    return {
        "module": "dashboard",
        "ok": True,
        "section": "3.1_main_dashboard",
        "title": "Main Dashboard",
        "account_overview": overview,
        "performance": performance,
        "system_status": system_status,
        "live_binance": live_snap,
        "balance_source": balance_source,
        "api_credentials_present": credentials_present(),
        # Account Overview flat aliases
        "initial_capital": overview["initial_capital_usdt"],
        "current_simulated_equity": overview["current_simulated_equity_usdt"],
        "available_balance": overview["available_balance_usdt"],
        "locked_balance": overview["locked_balance_usdt"],
        "active_positions": overview["active_positions"],
        "total_trades": overview["total_trades"],
        "total_buy_orders": overview["total_buy_orders"],
        "total_sell_orders": overview["total_sell_orders"],
        # Performance flat aliases
        "total_realized_net_pnl": performance["total_realized_net_pnl_usdt"],
        "unrealized_pnl": performance["unrealized_pnl_usdt"],
        "daily_pnl": performance["daily_pnl_usdt"],
        "weekly_pnl": performance["weekly_pnl_usdt"],
        "monthly_pnl": performance["monthly_pnl_usdt"],
        "total_trading_fees": performance["total_trading_fees_usdt"],
        "win_rate": performance["win_rate"],
        "win_rate_pct": performance["win_rate_pct"],
        "profit_factor": performance["profit_factor"],
        "profit_factor_display": performance["profit_factor_display"],
        "maximum_drawdown": performance["maximum_drawdown_pct"],
        # System status convenience
        "system_status_services": system_status.get("services"),
        "system_status_summary": system_status.get("summary"),
        "last_successful_data_update_ts": system_status.get("last_successful_data_update_ts"),
        "trading_mode": st.get("trading_mode"),
        "symbol": st.get("symbol"),
        "primary_symbol": st.get("primary_symbol") or st.get("symbol"),
        "multi_pair": st.get("multi_pair"),
        "price": st.get("price"),
        "signal": (st.get("signal") or {}).get("action"),
        "signal_score": (st.get("signal") or {}).get("score"),
        "running": st.get("running"),
        "live_orders_allowed": sec.live_orders_allowed,
        "live_block_reason": sec.reason,
        "api_ok": (st.get("api_monitor") or {}).get("ok"),
        "cycle": st.get("cycle"),
        "spot_only": True,
        "note": (
            "When API credentials are connected, Available/Locked/Equity show Binance spot balances. "
            "Live order placement remains legally gated. "
            "Multi-pair mode routes the best matching liquid USDT pair into the same TA gates."
        ),
    }
