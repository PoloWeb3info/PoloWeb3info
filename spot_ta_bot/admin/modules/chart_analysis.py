"""Admin Panel §4 — Professional Charting System."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.modules.charting import SUPPORTED_TIMEFRAMES, build_chart
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/chart-analysis", tags=["Admin: Chart Analysis"])


@router.get("/")
async def chart_analysis(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str = Query(default="15m"),
    limit: int = Query(default=300, ge=50, le=1000),
    chart_type: str = Query(default="candlestick"),
) -> dict:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    if interval not in SUPPORTED_TIMEFRAMES:
        raise HTTPException(status_code=400, detail=f"unsupported_timeframe:{interval}")
    bot = get_bot()
    client = None
    indicator_cfg = None
    regression_cfg = None
    if bot is not None:
        backend = getattr(bot, "backend", None)
        if backend is not None and getattr(backend, "market_data", None) is not None:
            client = backend.market_data.client
        cfg = getattr(bot, "cfg", None)
        if cfg is not None:
            indicator_cfg = getattr(cfg, "indicator", None)
            regression_cfg = getattr(cfg, "regression", None)
    try:
        payload = build_chart(
            symbol=sym,
            interval=interval,
            limit=limit,
            chart_type=chart_type,
            client=client,
            indicator_cfg=indicator_cfg,
            regression_cfg=regression_cfg,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
    return {
        "module": "chart_analysis",
        "title": "Professional Charting System",
        **payload,
    }
