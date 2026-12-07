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


class UniverseBody(BaseModel):
    universe_sync_enabled: bool | None = None
    max_universe_pairs: int | None = None  # 0 = all Binance USDT pairs
    min_universe_quote_volume: float | None = None
    pin_default_watchlist: bool | None = None
    multi_pair_enabled: bool | None = None
    min_scanner_score_for_route: float | None = None
    deep_scan_top_n: int | None = None
    max_entry_change_24h_pct: float | None = None
    max_scan_change_24h_pct: float | None = None


@router.get("/")
async def get_market_scanner(_: None = Depends(require_admin)) -> dict:
    import os

    from spot_ta_bot.modules.multi_pair import select_cycle_symbol
    from spot_ta_bot.status_io import read_status

    cfg = scanner.load_config()
    results = scanner.load_results()
    ctrl = load_controls()
    path = os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    st = read_status(path)
    multi = st.get("multi_pair") if isinstance(st.get("multi_pair"), dict) else None
    if not isinstance(multi, dict):
        multi = select_cycle_symbol(
            primary_symbol=str(st.get("primary_symbol") or st.get("symbol") or "BTC/USDT"),
            scanner_rows=results.get("rows") or [],
            open_position_symbol=None,
            multi_pair_enabled=cfg.multi_pair_enabled,
            min_scanner_score=cfg.min_scanner_score_for_route,
        )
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
        "multi_pair": multi,
        "multi_pair_enabled": cfg.multi_pair_enabled,
        "universe_sync_enabled": cfg.universe_sync_enabled,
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
        "note": "All USDT pairs light-scanned; deep top-N routed for TA. Entries need score≥75; parabolic 24h pumps are skipped.",
    }


@router.post("/scan")
async def run_scan(_: None = Depends(require_admin)) -> dict:
    try:
        payload = scanner.scan_markets(sync_universe=True)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {"module": "market_scanner", "ok": True, "action": "scan", **payload}


@router.post("/universe/sync")
async def sync_universe(_: None = Depends(require_admin)) -> dict:
    try:
        payload = scanner.sync_liquid_universe()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {"module": "market_scanner", "ok": True, "action": "universe_sync", **payload}


@router.post("/universe")
async def set_universe(body: UniverseBody, _: None = Depends(require_admin)) -> dict:
    cfg = scanner.update_universe_settings(body.model_dump(exclude_none=True))
    return {"ok": True, "action": "set_universe", "config": cfg.as_dict()}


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
