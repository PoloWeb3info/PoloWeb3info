"""PRD §17 — API Integration admin module."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.api_integration import ApiIntegrationEngine, full_catalog
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/api-integration", tags=["Admin: API Integration §17"])


def _engine() -> ApiIntegrationEngine:
    bot = get_bot()
    if bot is not None and hasattr(bot, "backend") and hasattr(bot.backend, "api_integration"):
        return bot.backend.api_integration
    return ApiIntegrationEngine()


def _symbol_default() -> str:
    st = current_status()
    return str(st.get("symbol") or "BTC/USDT")


@router.get("/")
async def api_integration_overview(_: None = Depends(require_admin)) -> dict:
    eng = _engine()
    return eng.admin_overview(symbol=_symbol_default())


@router.get("/catalog")
async def api_integration_catalog(_: None = Depends(require_admin)) -> dict:
    return full_catalog()


@router.get("/coverage")
async def api_integration_coverage(_: None = Depends(require_admin)) -> dict:
    eng = _engine()
    return {
        "ok": True,
        "module": "api_integration",
        "section": "17_api_integration",
        "rest": eng.client.coverage(),
        "realtime": eng.streams.coverage(),
        "rate_limit": eng.limiter.as_dict(),
    }


@router.get("/rate-limit")
async def api_integration_rate_limit(_: None = Depends(require_admin)) -> dict:
    eng = _engine()
    return {"ok": True, "section": "17_api_integration", "rate_limit": eng.limiter.as_dict()}


@router.get("/market-init")
async def api_integration_market_init(
    symbol: str | None = Query(default=None),
    force: bool = Query(default=False),
    _: None = Depends(require_admin),
) -> dict:
    eng = _engine()
    sym = symbol or _symbol_default()
    snap = eng.client.market_init_snapshot(sym, force=force)
    return {"ok": True, "module": "api_integration", "section": "17_api_integration", "snapshot": snap}


@router.get("/probe/market")
async def probe_market(
    endpoint: str = Query(
        default="best_bid_ask",
        description="exchange_information|historical_klines|ticker_24h|order_book|recent_trades|best_bid_ask",
    ),
    symbol: str | None = Query(default=None),
    force: bool = Query(default=True),
    _: None = Depends(require_admin),
) -> dict:
    eng = _engine()
    sym = symbol or _symbol_default()
    fn = {
        "exchange_information": lambda: eng.client.exchange_information([sym], force=force),
        "historical_klines": lambda: eng.client.historical_klines(sym, force=force),
        "ticker_24h": lambda: eng.client.ticker_24h(sym, force=force),
        "order_book": lambda: eng.client.order_book(sym, force=force),
        "recent_trades": lambda: eng.client.recent_trades(sym, force=force),
        "best_bid_ask": lambda: eng.client.best_bid_ask(sym, force=force),
    }.get(endpoint)
    if not fn:
        raise HTTPException(status_code=400, detail="unknown_market_endpoint")
    return {
        "ok": True,
        "module": "api_integration",
        "section": "17_api_integration",
        "endpoint": endpoint,
        "result": fn(),
    }


@router.get("/probe/account")
async def probe_account(
    endpoint: str = Query(
        default="account_information",
        description="account_information|balances|commission_information|open_orders|order_status",
    ),
    symbol: str | None = Query(default=None),
    force: bool = Query(default=True),
    _: None = Depends(require_admin),
) -> dict:
    eng = _engine()
    sym = symbol or _symbol_default()
    if endpoint == "account_information":
        result = eng.client.account_information(force=force)
    elif endpoint == "balances":
        result = eng.client.balances(force=force, include_amounts=False)
    elif endpoint == "commission_information":
        result = eng.client.commission_information(sym, force=force)
    elif endpoint == "open_orders":
        result = eng.client.open_orders(sym, force=force)
    elif endpoint == "order_status":
        result = {
            "ok": False,
            "endpoint_id": "order_status",
            "error": "orderId_required_use_query_params",
            "note": "Pass order via dedicated reconciliation tooling; probe lists capability only",
            "capability": True,
        }
    else:
        raise HTTPException(status_code=400, detail="unknown_account_endpoint")
    return {
        "ok": True,
        "module": "api_integration",
        "section": "17_api_integration",
        "endpoint": endpoint,
        "result": result,
    }


@router.get("/probe/execution")
async def probe_execution_catalog(_: None = Depends(require_admin)) -> dict:
    eng = _engine()
    return {
        "ok": True,
        "module": "api_integration",
        "section": "17_api_integration",
        "protective": eng.client.supported_protective_orders(),
        "new_order_gate": eng.client.new_order({"symbol": "BTCUSDT", "side": "BUY", "type": "LIMIT"}),
        "note": "Live placement refused until legal unlock; response shows gate behavior",
    }


@router.post("/streams/market")
async def ensure_market_streams(
    symbol: str | None = Query(default=None),
    _: None = Depends(require_admin),
) -> dict:
    eng = _engine()
    sym = symbol or _symbol_default()
    return {
        "ok": True,
        "module": "api_integration",
        "section": "17_api_integration",
        "result": eng.streams.ensure_market_streams(sym),
    }


class UserStreamBody(BaseModel):
    action: str = Field(default="start", description="start|stop|status")


@router.post("/streams/user")
async def user_data_stream(body: UserStreamBody, _: None = Depends(require_admin)) -> dict:
    eng = _engine()
    action = (body.action or "status").strip().lower()
    if action == "start":
        result = eng.streams.start_user_data_stream()
    elif action == "stop":
        result = eng.streams.stop_user_data_stream()
    elif action == "status":
        result = eng.streams.user_status()
    else:
        raise HTTPException(status_code=400, detail="unknown_action")
    return {
        "ok": True,
        "module": "api_integration",
        "section": "17_api_integration",
        "action": action,
        "result": result,
    }
