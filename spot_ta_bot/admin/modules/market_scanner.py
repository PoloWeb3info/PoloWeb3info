"""Admin Panel §3.4 — Market Scanner."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.modules import market_scanner as scanner
from spot_ta_bot.modules.strategy_controls import load_controls

router = APIRouter(prefix="/api/admin/market-scanner", tags=["Admin: Market Scanner"])


class SymbolBody(BaseModel):
    symbol: str


class FiltersBody(BaseModel):
    min_quote_volume_24h: float | None = None
    min_price_change_pct: float | None = None
    max_price_change_pct: float | None = None
    min_trading_volume: float | None = None
    max_spread_pct: float | None = None
    min_volatility_pct: float | None = None
    max_volatility_pct: float | None = None
    min_atr: float | None = None
    min_order_book_depth_quote: float | None = None
    min_liquidity_quote: float | None = None
    require_tradable: bool | None = None
    require_market_status_trading: bool | None = None


@router.get("/")
async def get_market_scanner(_: None = Depends(require_admin)) -> dict:
    cfg = scanner.load_config()
    results = scanner.load_results()
    ctrl = load_controls()
    return {
        "module": "market_scanner",
        "ok": True,
        "section": "3.4_market_scanner",
        "title": "Market Scanner",
        "scanner_enabled": ctrl.scanner_enabled,
        "config": cfg.as_dict(),
        "watchlist": cfg.watchlist,
        "filters": cfg.filters.as_dict(),
        "results": results,
        "rows": results.get("rows") or [],
        "scanned_at": results.get("scanned_at"),
        "display_columns": [
            "symbol",
            "current_price",
            "change_24h_pct",
            "quote_volume_24h",
            "bid_price",
            "ask_price",
            "spread_pct",
            "market_trend",
            "rsi",
            "ema_trend",
            "regression_trend",
            "signal_score",
            "strategy_status",
            "tradable",
            "market_status",
        ],
        "note": "exchange filters loaded dynamically from Binance exchangeInfo",
    }


@router.post("/scan")
async def run_scan(_: None = Depends(require_admin)) -> dict:
    try:
        payload = scanner.scan_markets()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {"module": "market_scanner", "ok": True, "action": "scan", **payload}


@router.post("/watchlist/add")
async def add_symbol(body: SymbolBody, _: None = Depends(require_admin)) -> dict:
    try:
        cfg = scanner.add_symbol(body.symbol)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"ok": True, "action": "add_symbol", "watchlist": cfg.watchlist, "config": cfg.as_dict()}


@router.post("/watchlist/remove")
async def remove_symbol(body: SymbolBody, _: None = Depends(require_admin)) -> dict:
    cfg = scanner.remove_symbol(body.symbol)
    return {"ok": True, "action": "remove_symbol", "watchlist": cfg.watchlist, "config": cfg.as_dict()}


@router.post("/filters")
async def set_filters(body: FiltersBody, _: None = Depends(require_admin)) -> dict:
    updates = body.model_dump(exclude_none=True)
    cfg = scanner.update_filters(updates)
    return {"ok": True, "action": "set_filters", "filters": cfg.filters.as_dict(), "config": cfg.as_dict()}
