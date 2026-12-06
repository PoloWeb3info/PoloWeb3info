"""PRD §6 — Technical Indicator Engine / Indicator Management admin API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.indicator_management import (
    DEFAULT_INDICATOR_TIMEFRAMES,
    INDICATOR_CATALOG,
    apply_indicator_settings_to_bot,
    build_management_payload,
    commit_indicator_signals,
    compare_indicator_performance,
    default_indicator_entries,
    detect_indicator_signals,
    load_indicator_history,
    load_indicator_settings,
    save_indicator_settings,
)
from spot_ta_bot.modules.analysis.indicators import (
    INDICATOR_SOURCES,
    IndicatorConfig,
    compute_indicators,
)
from spot_ta_bot.modules.charting import split_closed_and_forming
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/indicators", tags=["Admin: Indicator Management"])


class IndicatorEntryPatch(BaseModel):
    enabled: bool | None = None
    timeframe: str | None = None
    source: str | None = None
    params: dict[str, Any] | None = None
    signal_conditions: dict[str, Any] | None = None
    weight: float | None = Field(default=None, ge=0, le=10)


class IndicatorSettingsBody(BaseModel):
    ema_fast: int | None = Field(default=None, ge=2, le=200)
    ema_slow: int | None = Field(default=None, ge=3, le=400)
    ema_50: int | None = Field(default=None, ge=5, le=400)
    ema_200: int | None = Field(default=None, ge=10, le=500)
    rsi_period: int | None = Field(default=None, ge=2, le=100)
    rsi_buy_below: float | None = None
    rsi_sell_above: float | None = None
    macd_fast: int | None = Field(default=None, ge=2, le=100)
    macd_slow: int | None = Field(default=None, ge=3, le=200)
    macd_signal: int | None = Field(default=None, ge=2, le=100)
    bb_period: int | None = Field(default=None, ge=2, le=200)
    bb_std: float | None = Field(default=None, ge=0.1, le=10)
    atr_period: int | None = Field(default=None, ge=2, le=100)
    volume_ma: int | None = Field(default=None, ge=2, le=200)
    volume_breakout_ratio: float | None = Field(default=None, ge=1.0, le=20)
    volume_unusual_ratio: float | None = Field(default=None, ge=1.0, le=50)
    adx_period: int | None = Field(default=None, ge=2, le=100)
    adx_trend_threshold: float | None = Field(default=None, ge=0, le=100)
    supertrend_atr_mult: float | None = Field(default=None, ge=0.5, le=20)
    stoch_rsi_period: int | None = Field(default=None, ge=2, le=100)
    stoch_rsi_k: int | None = Field(default=None, ge=1, le=50)
    stoch_rsi_d: int | None = Field(default=None, ge=1, le=50)
    sr_lookback: int | None = Field(default=None, ge=5, le=200)
    anti_redundancy: bool | None = None
    source: str | None = None
    active_timeframe: str | None = None
    timeframes: list[str] | None = None
    indicators: dict[str, IndicatorEntryPatch] | None = None


def _effective_cfg() -> IndicatorConfig:
    bot = get_bot()
    base = bot.cfg.indicator if bot is not None else IndicatorConfig()
    return load_indicator_settings(base)


def _client() -> BinancePublicClient:
    return BinancePublicClient()


def _fetch_closed(symbol: str, interval: str, limit: int = 250) -> list[dict[str, float]]:
    bot = get_bot()
    client = bot.backend.market_data.client if bot is not None else BinancePublicClient()
    raw = client.fetch_klines(symbol, interval=interval, limit=limit)
    closed, _forming = split_closed_and_forming(raw)
    return closed or raw


def _live_compute(symbol: str | None = None, interval: str | None = None) -> dict[str, Any]:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    cfg = _effective_cfg()
    tf = interval or cfg.active_timeframe or st.get("kline_interval") or "15m"
    candles = _fetch_closed(sym, tf)
    computed = compute_indicators(candles, cfg)
    close_ts = 0
    if candles:
        ts = float(candles[-1].get("ts") or 0)
        close_ts = int(ts // 1000) if ts > 1e12 else int(ts)
    signals = detect_indicator_signals(
        values=computed.get("values") or {},
        cfg=cfg,
        candle_close_ts=close_ts,
    )
    if computed.get("ready") and signals:
        commit_indicator_signals(
            symbol=sym,
            interval=tf,
            candle_close_ts=close_ts,
            signals=signals,
        )
    management = build_management_payload(
        cfg=cfg,
        live_values=computed.get("values"),
        computed=computed,
        symbol=sym,
        interval=tf,
    )
    return {
        "symbol": sym,
        "interval": tf,
        "candle_count": len(candles),
        "computed": computed,
        "active_signals": signals,
        "management": management,
    }


@router.get("/")
async def get_indicators(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str | None = Query(default=None),
) -> dict:
    cfg = _effective_cfg()
    st = current_status()
    live_status = (st.get("analysis") or {}).get("indicators") or {}
    try:
        live = _live_compute(symbol=symbol, interval=interval)
    except Exception as exc:  # noqa: BLE001
        # Fall back to status snapshot if public fetch fails
        live = {
            "symbol": symbol or st.get("symbol") or "BTC/USDT",
            "interval": interval or cfg.active_timeframe,
            "candle_count": 0,
            "computed": {"ready": bool(live_status), "values": live_status if isinstance(live_status, dict) else {}},
            "active_signals": [],
            "management": build_management_payload(
                cfg=cfg,
                live_values=live_status if isinstance(live_status, dict) else (live_status.get("values") if isinstance(live_status, dict) else {}),
                symbol=symbol or st.get("symbol"),
                interval=interval or cfg.active_timeframe,
            ),
            "warning": str(exc)[:200],
        }
    return {
        "module": "indicators",
        "ok": True,
        "title": "Technical Indicator Engine",
        "section": "6.1_required_indicators",
        "sections": ["6_technical_indicator_engine", "6.1_required_indicators"],
        "features": [
            "automatic_indicator_calculation",
            "indicator_management_page",
            "required_ema_9_20_50_200",
            "required_rsi_14_30_70",
            "required_macd_12_26_9",
            "required_bollinger_20_2",
            "required_atr_14",
            "required_adx_14_threshold_20",
            "required_volume_analysis",
            "required_vwap",
            "optional_stoch_rsi_supertrend_obv_pivots_sr",
            "anti_redundancy_trend_family",
            "enable_disable_indicator",
            "change_parameters",
            "select_timeframe",
            "change_source",
            "configure_signal_conditions",
            "configure_indicator_weight",
            "see_current_value",
            "view_historical_signals",
            "compare_indicator_performance",
        ],
        "catalog": list(INDICATOR_CATALOG),
        "defaults": {
            "source": "close",
            "timeframes": list(DEFAULT_INDICATOR_TIMEFRAMES),
            "indicators": default_indicator_entries(),
        },
        "supported_sources": list(INDICATOR_SOURCES),
        "config": cfg.as_dict(),
        "admin_controls": cfg.as_dict(),
        "symbol": live["symbol"],
        "interval": live["interval"],
        "live_values": (live["computed"] or {}).get("values") or {},
        "computed": live.get("computed"),
        "active_signals": live.get("active_signals") or [],
        "management": live.get("management"),
        "indicators": (live.get("management") or {}).get("indicators") or [],
        "status_snapshot": live_status,
        "warning": live.get("warning"),
    }


@router.get("/history")
async def indicator_history(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str | None = Query(default=None),
    indicator_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    hist = load_indicator_history(limit=limit * 3)
    rows = [
        s
        for s in hist.get("signals") or []
        if s.get("symbol") == sym
        and (interval is None or s.get("interval") == interval)
        and (indicator_id is None or s.get("indicator_id") == indicator_id)
    ][-limit:]
    return {
        "ok": True,
        "module": "indicators",
        "section": "6.1_required_indicators",
        "symbol": sym,
        "interval": interval,
        "indicator_id": indicator_id,
        "signals": rows,
        "count": len(rows),
    }


@router.get("/compare")
async def indicator_compare(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str | None = Query(default=None),
    lookback: int = Query(default=200, ge=10, le=2000),
) -> dict:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    return compare_indicator_performance(symbol=sym, interval=interval, lookback_signals=lookback)


@router.get("/settings")
async def get_settings(_: None = Depends(require_admin)) -> dict:
    cfg = _effective_cfg()
    return {
        "ok": True,
        "module": "indicators",
        "settings": cfg.as_dict(),
        "defaults": default_indicator_entries(),
        "supported_sources": list(INDICATOR_SOURCES),
    }


@router.post("/settings")
async def post_settings(body: IndicatorSettingsBody, _: None = Depends(require_admin)) -> dict:
    cfg = _effective_cfg()
    data = body.model_dump(exclude_none=True)
    entries = dict(cfg.indicators or default_indicator_entries())

    flat_map = {
        "ema_fast": ("ema", "ema_fast"),
        "ema_slow": ("ema", "ema_slow"),
        "ema_50": ("ema", "ema_50"),
        "ema_200": ("ema", "ema_200"),
        "rsi_period": ("rsi", "rsi_period"),
        "rsi_buy_below": ("rsi", "rsi_buy_below"),
        "rsi_sell_above": ("rsi", "rsi_sell_above"),
        "macd_fast": ("macd", "macd_fast"),
        "macd_slow": ("macd", "macd_slow"),
        "macd_signal": ("macd", "macd_signal"),
        "bb_period": ("bollinger", "bb_period"),
        "bb_std": ("bollinger", "bb_std"),
        "atr_period": ("atr", "atr_period"),
        "volume_ma": ("volume", "volume_ma"),
        "volume_breakout_ratio": ("volume", "volume_breakout_ratio"),
        "volume_unusual_ratio": ("volume", "volume_unusual_ratio"),
        "adx_period": ("adx", "adx_period"),
        "adx_trend_threshold": ("adx", "adx_trend_threshold"),
        "supertrend_atr_mult": ("supertrend", "supertrend_atr_mult"),
        "stoch_rsi_period": ("stoch_rsi", "stoch_rsi_period"),
        "stoch_rsi_k": ("stoch_rsi", "stoch_rsi_k"),
        "stoch_rsi_d": ("stoch_rsi", "stoch_rsi_d"),
        "sr_lookback": ("support_resistance", "sr_lookback"),
    }
    for key, (iid, pkey) in flat_map.items():
        if key in data:
            entries.setdefault(iid, default_indicator_entries()[iid])
            entries[iid].setdefault("params", {})
            entries[iid]["params"][pkey] = data[key]
            if hasattr(cfg, key):
                setattr(cfg, key, data[key])

    if "source" in data:
        src = str(data["source"]).strip().lower()
        if src not in INDICATOR_SOURCES:
            raise HTTPException(status_code=400, detail=f"unsupported_source:{src}")
        cfg.source = src
        for e in entries.values():
            e["source"] = src
    if "active_timeframe" in data:
        cfg.active_timeframe = str(data["active_timeframe"])
        for e in entries.values():
            e["timeframe"] = cfg.active_timeframe
    if "timeframes" in data and data["timeframes"]:
        cfg.timeframes = tuple(data["timeframes"])

    if "indicators" in data and isinstance(data["indicators"], dict):
        for iid, patch in data["indicators"].items():
            if iid not in entries:
                continue
            if not isinstance(patch, dict):
                continue
            if "enabled" in patch and patch["enabled"] is not None:
                entries[iid]["enabled"] = bool(patch["enabled"])
            if patch.get("timeframe"):
                entries[iid]["timeframe"] = str(patch["timeframe"])
            if patch.get("source"):
                src = str(patch["source"]).lower()
                if src not in INDICATOR_SOURCES:
                    raise HTTPException(status_code=400, detail=f"unsupported_source:{src}")
                entries[iid]["source"] = src
            if isinstance(patch.get("params"), dict):
                entries[iid].setdefault("params", {}).update(patch["params"])
            if isinstance(patch.get("signal_conditions"), dict):
                entries[iid]["signal_conditions"] = {
                    **(entries[iid].get("signal_conditions") or {}),
                    **patch["signal_conditions"],
                }
            if patch.get("weight") is not None:
                entries[iid]["weight"] = float(patch["weight"])

    # Sync RSI signal thresholds from params if present
    rsi_params = (entries.get("rsi") or {}).get("params") or {}
    if "rsi_buy_below" in rsi_params:
        cfg.rsi_buy_below = float(rsi_params["rsi_buy_below"])
    if "rsi_sell_above" in rsi_params:
        cfg.rsi_sell_above = float(rsi_params["rsi_sell_above"])

    cfg.indicators = entries
    cfg.enabled = {k: bool(v.get("enabled", True)) for k, v in entries.items()}
    cfg.weights = {k: float(v.get("weight", 1.0)) for k, v in entries.items()}
    if "anti_redundancy" in data:
        cfg.anti_redundancy = bool(data["anti_redundancy"])
    # Pull numeric params onto flat fields
    for iid, e in entries.items():
        for pk, pv in (e.get("params") or {}).items():
            if hasattr(cfg, pk):
                setattr(cfg, pk, type(getattr(cfg, pk))(pv))

    saved = save_indicator_settings(cfg)
    apply_indicator_settings_to_bot(saved)
    return {
        "ok": True,
        "module": "indicators",
        "section": "6_technical_indicator_engine",
        "saved": saved.as_dict(),
        "applies_on": "hot_apply",
    }


@router.post("/")
async def set_indicators(body: IndicatorSettingsBody, auth: None = Depends(require_admin)) -> dict:
    """Backward-compatible alias for POST /settings."""
    return await post_settings(body, auth)
