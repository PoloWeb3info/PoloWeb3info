"""PRD §7 — Automatic Market Structure Analysis admin API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.charting import split_closed_and_forming
from spot_ta_bot.modules.market.structure import MarketStructureConfig, analyze_market_structure
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/market-structure", tags=["Admin: Market Structure Engine"])


class StructureSettingsBody(BaseModel):
    pivot_left: int | None = Field(default=None, ge=1, le=20)
    pivot_right: int | None = Field(default=None, ge=1, le=20)
    zone_merge_atr_mult: float | None = Field(default=None, ge=0.05, le=5)
    zone_padding_atr_mult: float | None = Field(default=None, ge=0, le=2)
    breakout_buffer_atr_mult: float | None = Field(default=None, ge=0, le=1)
    retest_lookback: int | None = Field(default=None, ge=2, le=50)
    fake_breakout_max_bars: int | None = Field(default=None, ge=1, le=20)
    max_zones: int | None = Field(default=None, ge=2, le=20)
    atr_period: int | None = Field(default=None, ge=2, le=100)


_CFG = MarketStructureConfig()


def _cfg() -> MarketStructureConfig:
    return _CFG


@router.get("/")
async def market_structure(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str | None = Query(default=None),
    pivot_left: int | None = Query(default=None, ge=1, le=20),
    pivot_right: int | None = Query(default=None, ge=1, le=20),
) -> dict:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    tf = interval or st.get("kline_interval") or "15m"
    cfg = _cfg().normalized()
    if pivot_left is not None:
        cfg.pivot_left = pivot_left
    if pivot_right is not None:
        cfg.pivot_right = pivot_right

    bot = get_bot()
    client = bot.backend.market_data.client if bot is not None else BinancePublicClient()
    raw = client.fetch_klines(sym, interval=tf, limit=300)
    closed, forming = split_closed_and_forming(raw)
    analysis = closed or raw
    ms = analyze_market_structure(analysis, cfg)
    live = ((st.get("market") or {}).get("market_structure")) or {}
    return {
        "ok": True,
        "module": "market_structure",
        "title": "Automatic Market Structure Analysis",
        "section": "7_automatic_market_structure_analysis",
        "symbol": sym,
        "interval": tf,
        "candle_count_closed": len(closed),
        "forming_present": forming is not None,
        "config": cfg.as_dict(),
        "analysis": ms,
        "status_snapshot": live,
        "features": ms.get("features")
        or [
            "swing_high",
            "swing_low",
            "higher_high",
            "higher_low",
            "lower_high",
            "lower_low",
            "break_of_structure",
            "change_of_character",
            "support_zones",
            "resistance_zones",
            "breakout",
            "retest",
            "fake_breakout",
            "auto_draw_sr_zones",
            "confirmed_pivots_only",
        ],
        "note": ms.get("note"),
    }


@router.get("/settings")
async def get_settings(_: None = Depends(require_admin)) -> dict:
    return {"ok": True, "module": "market_structure", "settings": _cfg().as_dict()}


@router.post("/settings")
async def post_settings(body: StructureSettingsBody, _: None = Depends(require_admin)) -> dict:
    global _CFG
    cfg = _cfg().normalized()
    data = body.model_dump(exclude_none=True)
    for k, v in data.items():
        if hasattr(cfg, k):
            setattr(cfg, k, v)
    _CFG = cfg.normalized()
    return {"ok": True, "module": "market_structure", "saved": _CFG.as_dict(), "applies_on": "hot_apply"}
