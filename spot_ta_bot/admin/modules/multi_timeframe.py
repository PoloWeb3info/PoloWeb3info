"""PRD §8 — Multi-Timeframe Analysis admin API."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.multi_timeframe import (
    DEFAULT_MTF_TIMEFRAMES,
    MultiTimeframeConfig,
    analyze_multi_timeframe,
    fetch_and_analyze_mtf,
)
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/multi-timeframe", tags=["Admin: Multi-Timeframe Analysis"])


class MtfSettingsBody(BaseModel):
    timeframes: list[str] | None = None
    required_timeframes: list[str] | None = None
    optional_timeframes: list[str] | None = None
    entry_timeframe: str | None = None
    direction_timeframe: str | None = None
    confirmation_timeframe: str | None = None
    execution_timeframe: str | None = None
    execution_optional: bool | None = None
    htf_strong_bearish_blocks_buy: bool | None = None
    htf_conflict_score_scale: float | None = Field(default=None, ge=0, le=1)
    min_buy_confluence: int | None = Field(default=None, ge=2, le=10)


_CFG = MultiTimeframeConfig()


def _cfg() -> MultiTimeframeConfig:
    bot = get_bot()
    if bot is not None and hasattr(bot.cfg, "multi_timeframe"):
        return bot.cfg.multi_timeframe.normalized()
    return _CFG.normalized()


def _apply_cfg(cfg: MultiTimeframeConfig) -> MultiTimeframeConfig:
    global _CFG
    _CFG = cfg.normalized()
    bot = get_bot()
    if bot is not None and hasattr(bot.cfg, "multi_timeframe"):
        # Mutate nested config (SystemConfig may be frozen)
        live = bot.cfg.multi_timeframe
        for k, v in _CFG.__dict__.items():
            if hasattr(live, k):
                try:
                    object.__setattr__(live, k, v)
                except Exception:  # noqa: BLE001
                    setattr(live, k, v)
        if hasattr(bot.backend, "multi_timeframe"):
            bot.backend.multi_timeframe.config = _CFG
    return _CFG


@router.get("/")
async def multi_timeframe(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
) -> dict:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    cfg = _cfg()
    bot = get_bot()
    client = bot.backend.market_data.client if bot is not None else BinancePublicClient()
    ind_cfg = bot.cfg.indicator if bot is not None else None
    reg_cfg = bot.cfg.regression if bot is not None else None
    analysis = fetch_and_analyze_mtf(
        symbol=sym,
        fetch_klines=client.fetch_klines,
        cfg=cfg,
        indicator_cfg=ind_cfg,
        regression_cfg=reg_cfg,
    )
    live = st.get("multi_timeframe") or {}
    return {
        "ok": True,
        "module": "multi_timeframe",
        "title": "Multi-Timeframe Analysis",
        "section": "8_multi_timeframe_analysis",
        "symbol": sym,
        "config": cfg.as_dict(),
        "analysis": analysis,
        "status_snapshot": {
            "ready": live.get("ready"),
            "sync_ts_ms": (live.get("sync") or {}).get("sync_ts_ms") if isinstance(live.get("sync"), dict) else live.get("sync_ts_ms"),
            "confluence": live.get("confluence"),
        },
        "features": analysis.get("features")
        or [
            "multi_timeframe_analysis",
            "tf_1h_main_direction",
            "tf_15m_trend_confirmation",
            "tf_5m_main_entry",
            "tf_1m_optional_execution",
            "synchronized_closed_candles",
            "no_incomplete_htf_with_complete_ltf",
            "htf_bearish_veto_or_score_penalty",
            "buy_confluence_evaluation",
        ],
        "recommended": {
            "1h": "Main market direction",
            "15m": "Trend confirmation",
            "5m": "Main entry analysis",
            "1m": "Optional execution timing",
        },
        "note": analysis.get("note"),
        "default_timeframes": list(DEFAULT_MTF_TIMEFRAMES),
    }


@router.get("/settings")
async def get_settings(_: None = Depends(require_admin)) -> dict:
    return {"ok": True, "module": "multi_timeframe", "settings": _cfg().as_dict()}


@router.post("/settings")
async def post_settings(body: MtfSettingsBody, _: None = Depends(require_admin)) -> dict:
    cfg = _cfg()
    data = body.model_dump(exclude_none=True)
    for k, v in data.items():
        if k in {"timeframes", "required_timeframes", "optional_timeframes"} and v is not None:
            setattr(cfg, k, tuple(str(t) for t in v))
        elif hasattr(cfg, k):
            setattr(cfg, k, v)
    saved = _apply_cfg(cfg)
    return {"ok": True, "module": "multi_timeframe", "saved": saved.as_dict(), "applies_on": "hot_apply"}


@router.get("/sync-demo")
async def sync_demo(_: None = Depends(require_admin)) -> dict:
    """Explain sync rule without live market fetch."""
    return {
        "ok": True,
        "module": "multi_timeframe",
        "rule": "shared_closed_candle_timestamp",
        "sync_ts": "min(last_closed_end_ms across required timeframes)",
        "never": "combine completed 5m with incomplete 1h as if both final",
        "forming_candles": "excluded from analysis on every timeframe",
        "htf_veto": "strongly bearish 1h rejects or down-scores lower-TF BUY",
    }
