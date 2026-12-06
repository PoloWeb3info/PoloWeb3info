"""Admin Panel §5 — Regression Trend Advanced Auto Drawing Engine (§5.1 + §5.2)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.regression import (
    DEFAULT_REGRESSION_TIMEFRAMES,
    SUPPORTED_REGRESSION_SOURCES,
    RegressionConfig,
    apply_regression_settings_to_bot,
    compute_regression,
    load_regression_settings,
    regression_drawing_overlay,
    save_regression_settings,
)
from spot_ta_bot.modules.charting import (
    _ohlc_series,
    analysis_candles_for_signals,
    split_closed_and_forming,
)
from spot_ta_bot.modules.analysis.regression_drawing import apply_regression_drawing_rules
from spot_ta_bot.modules.analysis.regression_history import load_history
from spot_ta_bot.modules.signals.regression_channel import detect_regression_channel_signals
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/regression", tags=["Admin: Regression Trend Engine"])


class RegressionSettingsBody(BaseModel):
    source: str | None = None
    lookback: int | None = Field(default=None, ge=10, le=500)
    upper_deviation: float | None = Field(default=None, ge=0, le=10)
    lower_deviation: float | None = Field(default=None, ge=0, le=10)
    channel_enabled: bool | None = None
    show_regression_line: bool | None = None
    show_channel: bool | None = None
    signals_enabled: bool | None = None
    active_timeframe: str | None = None
    timeframes: list[str] | None = None
    slope_normalize: str | None = None
    atr_period: int | None = Field(default=None, ge=2, le=100)
    min_slope_norm: float | None = Field(default=None, ge=0)
    sideways_slope_norm: float | None = Field(default=None, ge=0)
    min_r_squared: float | None = Field(default=None, ge=0, le=1)
    baseline_bias_frac: float | None = Field(default=None, ge=0.5, le=1)
    major_bearish_regime_bps: float | None = None
    block_bullish_on_downtrend_regime: bool | None = None


def _effective_cfg() -> RegressionConfig:
    bot = get_bot()
    base = bot.cfg.regression if bot is not None else RegressionConfig()
    return load_regression_settings(base)


def _client() -> BinancePublicClient:
    bot = get_bot()
    if bot is not None:
        return bot.backend.market_data.client
    return BinancePublicClient()


def _build_tf_drawing(
    *,
    symbol: str,
    interval: str,
    cfg: RegressionConfig,
    client: BinancePublicClient,
) -> dict:
    limit = max(cfg.lookback + 5, 120)
    raw = client.fetch_klines(symbol, interval=interval, limit=limit)
    closed, forming = split_closed_and_forming(raw)
    analysis = analysis_candles_for_signals(raw)
    overlay = regression_drawing_overlay(analysis, cfg)
    reg = overlay.get("raw") or compute_regression(analysis, cfg)
    # Lightweight market stub for §5.4 volume/structure context
    vols = [float(c.get("volume") or 0) for c in analysis]
    vol_ma = sum(vols[-20:]) / max(1, min(20, len(vols))) if vols else 0
    vol_ratio = (vols[-1] / vol_ma) if vol_ma else 0
    closes = [float(c["close"]) for c in analysis]
    structure = "range"
    if len(closes) >= 30:
        third = max(1, len(closes) // 3)
        m1 = sum(closes[:third]) / third
        m2 = sum(closes[third : 2 * third]) / max(1, len(closes[third : 2 * third]))
        m3 = sum(closes[2 * third :]) / max(1, len(closes[2 * third :]))
        if m3 > m2 > m1:
            structure = "uptrend"
        elif m3 < m2 < m1:
            structure = "downtrend"
    from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators

    bot = get_bot()
    ind_cfg = bot.cfg.indicator if bot is not None else IndicatorConfig()
    ind = compute_indicators(analysis, ind_cfg)
    channel_signals = detect_regression_channel_signals(
        candles=analysis,
        regression=reg,
        indicators=ind,
        market={"structure": {"trend": structure}, "volume": {"ratio": vol_ratio, "ma20": vol_ma}},
        htf_trend=structure,
        enabled=bool(cfg.signals_enabled),
    )
    # Detect lookback change vs last persisted drawing frame
    hist = load_history(limit=50)
    last_lb = None
    for fr in reversed(hist.get("drawings") or []):
        if fr.get("symbol") == symbol and fr.get("interval") == interval:
            last_lb = fr.get("lookback")
            break
    lookback_changed = last_lb is not None and int(last_lb) != int(cfg.lookback)
    reg = apply_regression_drawing_rules(
        symbol=symbol,
        interval=interval,
        closed_candles=analysis,
        regression={**reg, "channel_signals": channel_signals},
        channel_signals=channel_signals,
        lookback=cfg.lookback,
        lookback_changed=lookback_changed,
        persist=True,
    )
    display = analysis if analysis else closed
    return {
        "interval": interval,
        "candle_count_raw": len(raw),
        "candle_count_closed": len(closed),
        # Embed OHLC so the admin UI does not need a second chart-analysis round-trip.
        "candlestick": _ohlc_series(display),
        "forming_candle": (
            {
                "time": int((forming.get("ts") or 0) // 1000)
                if float(forming.get("ts") or 0) > 1e12
                else int(forming.get("ts") or 0),
                "close": float(forming["close"]),
            }
            if forming
            else None
        ),
        "ready": bool(reg.get("ready")),
        "trend": reg.get("trend"),
        "classification": reg.get("classification"),
        "trend_analysis": reg.get("trend_analysis") or overlay.get("trend_analysis"),
        "b0": reg.get("b0"),
        "b1": reg.get("b1"),
        "intercept": reg.get("intercept"),
        "slope": reg.get("slope"),
        "r_squared": reg.get("r_squared"),
        "residual_std": reg.get("residual_std"),
        "distance_to_regression": reg.get("distance_to_regression"),
        "slope_bps_per_bar": reg.get("slope_bps_per_bar"),
        "formula": reg.get("formula"),
        "regression_line": reg.get("regression_line"),
        "regression_channel": reg.get("regression_channel") or reg.get("channel"),
        "trendline": reg.get("trendline"),
        "channel": reg.get("channel"),
        "lines": overlay.get("lines") or {},
        "visibility": reg.get("visibility") or overlay.get("visibility"),
        "auto_drawing": reg.get("auto_drawing"),
        "metrics": overlay.get("metrics") or {},
        "signals_enabled": reg.get("signals_enabled"),
        "channel_signals": channel_signals,
        "drawing_rules": reg.get("drawing_rules"),
        "history_markers": reg.get("history_markers") or [],
        "history_commit": reg.get("history_commit"),
        "signal_candles_closed_only": True,
        "no_future_leakage": True,
        "no_repaint_confirmed_signals": True,
    }


def _envelope(
    *,
    sym: str,
    primary: str,
    cfg: RegressionConfig,
    primary_payload: dict,
    drawings: dict[str, dict],
    preview: bool = False,
) -> dict:
    st = current_status()
    live_status_reg = (st.get("analysis") or {}).get("regression") or {}
    return {
        "module": "regression",
        "ok": True,
        "title": "Regression Trend — Advanced Auto Drawing Engine",
        "section": "5.5_regression_drawing_rules",
        "sections": [
            "5.1_linear_regression_trendline",
            "5.2_regression_channel",
            "5.3_regression_trend_analysis",
            "5.4_regression_channel_trading_signals",
            "5.5_regression_drawing_rules",
        ],
        "symbol": sym,
        "primary_interval": primary,
        "preview": preview,
        "candlestick": primary_payload.get("candlestick") or [],
        "primary_only": len(drawings) <= 1,
        "defaults": {
            "source": "close",
            "lookback": 100,
            "upper_deviation": 2.0,
            "lower_deviation": 2.0,
            "timeframes": list(DEFAULT_REGRESSION_TIMEFRAMES),
            "calculation": "least_squares_linear_regression",
            "formula": "y_hat = b0 + b1 * x ; upper = y_hat + u*σ ; lower = y_hat - l*σ",
            "channel_enabled": True,
            "show_regression_line": True,
            "show_channel": True,
            "signals_enabled": True,
            "slope_normalize": "price_bps",
            "min_slope_norm": 2.0,
            "sideways_slope_norm": 1.0,
            "min_r_squared": 0.45,
            "baseline_bias_frac": 0.55,
            "max_bullish_channel_position": 0.85,
        },
        "admin_controls": {
            "channel_enabled": cfg.channel_enabled,
            "lookback": cfg.lookback,
            "upper_deviation": cfg.upper_deviation,
            "lower_deviation": cfg.lower_deviation,
            "source": cfg.source,
            "active_timeframe": cfg.active_timeframe or primary,
            "show_regression_line": cfg.show_regression_line,
            "show_channel": cfg.show_channel,
            "signals_enabled": cfg.signals_enabled,
            "slope_normalize": cfg.slope_normalize,
            "atr_period": cfg.atr_period,
            "min_slope_norm": cfg.min_slope_norm,
            "sideways_slope_norm": cfg.sideways_slope_norm,
            "min_r_squared": cfg.min_r_squared,
            "baseline_bias_frac": cfg.baseline_bias_frac,
            "major_bearish_regime_bps": cfg.major_bearish_regime_bps,
            "block_bullish_on_downtrend_regime": cfg.block_bullish_on_downtrend_regime,
            "max_bullish_channel_position": getattr(cfg, "max_bullish_channel_position", 0.85),
            "supported_sources": list(SUPPORTED_REGRESSION_SOURCES),
            "supported_timeframes": list(DEFAULT_REGRESSION_TIMEFRAMES),
            "classifications": ["bullish", "bearish", "sideways"],
        },
        "config": cfg.as_dict(),
        "primary": primary_payload,
        "drawings_by_timeframe": drawings,
        "runtime_status_regression": {
            "trend": live_status_reg.get("trend"),
            "slope_bps_per_bar": live_status_reg.get("slope_bps_per_bar"),
            "trendline": live_status_reg.get("trendline"),
            "channel": live_status_reg.get("channel"),
            "regression_channel": live_status_reg.get("regression_channel"),
            "channel_position": live_status_reg.get("channel_position"),
            "b0": live_status_reg.get("b0") or live_status_reg.get("intercept"),
            "b1": live_status_reg.get("b1") or live_status_reg.get("slope"),
            "r_squared": live_status_reg.get("r_squared"),
            "residual_std": live_status_reg.get("residual_std"),
            "distance_to_regression": live_status_reg.get("distance_to_regression"),
            "signals_enabled": live_status_reg.get("signals_enabled"),
        },
        "features": [
            "linear_regression_trendline",
            "automatic_regression_channel",
            "upper_middle_lower_lines",
            "configurable_residual_deviation",
            "separate_upper_lower_deviation",
            "least_squares",
            "configurable_lookback",
            "close_source_default",
            "auto_drawing_continuous_update",
            "admin_enable_disable_channel",
            "admin_line_visibility",
            "admin_channel_visibility",
            "admin_regression_signals_toggle",
            "deterministic_candle_indexing",
            "multi_timeframe_5m_15m_1h",
            "automatic_regression_trend_analysis",
            "bullish_bearish_sideways",
            "normalized_slope_price_or_atr",
            "configurable_classification_thresholds",
            "regression_channel_trading_signals",
            "lower_channel_reclaim_buy",
            "upper_channel_rejection_exit",
            "regression_breakout",
            "regression_retest",
            "regression_trend_reversal_warning",
            "spot_only_never_opens_short",
            "regression_drawing_rules",
            "auto_update_on_closed_candle",
            "recalculate_on_lookback_change",
            "breakout_retest_point_markers",
            "trend_labels_slope_r2_distance",
            "historical_signal_drawing_store",
            "no_future_leakage",
            "no_repaint_confirmed_signals",
            "embedded_candlestick_for_admin_chart",
            "primary_only_fast_path",
        ],
        "trend": primary_payload.get("trend"),
        "classification": primary_payload.get("classification"),
        "trend_analysis": primary_payload.get("trend_analysis"),
        "channel_signals": primary_payload.get("channel_signals"),
        "drawing_rules": primary_payload.get("drawing_rules"),
        "history_markers": primary_payload.get("history_markers"),
        "slope_bps_per_bar": primary_payload.get("slope_bps_per_bar"),
        "trendline": primary_payload.get("trendline"),
        "channel": primary_payload.get("channel"),
        "regression_channel": primary_payload.get("regression_channel"),
        "b0": primary_payload.get("b0"),
        "b1": primary_payload.get("b1"),
        "r_squared": primary_payload.get("r_squared"),
        "residual_std": primary_payload.get("residual_std"),
        "distance_to_regression": primary_payload.get("distance_to_regression"),
        "lines": primary_payload.get("lines"),
        "visibility": primary_payload.get("visibility"),
    }


def _payload(
    symbol: str | None = None,
    interval: str | None = None,
    *,
    primary_only: bool = False,
) -> dict:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    cfg = _effective_cfg()
    tfs = list(cfg.timeframes) if cfg.timeframes else list(DEFAULT_REGRESSION_TIMEFRAMES)
    primary = interval or cfg.active_timeframe or (st.get("kline_interval") or tfs[0])
    client = _client()
    drawings: dict[str, dict] = {}
    drawings[primary] = _build_tf_drawing(symbol=sym, interval=primary, cfg=cfg, client=client)
    if not primary_only:
        for tf in tfs:
            if tf not in drawings:
                drawings[tf] = _build_tf_drawing(symbol=sym, interval=tf, cfg=cfg, client=client)
    primary_payload = drawings.get(primary) or next(iter(drawings.values()))
    return _envelope(
        sym=sym,
        primary=primary,
        cfg=cfg,
        primary_payload=primary_payload,
        drawings=drawings,
        preview=False,
    )


@router.get("/")
async def regression(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str | None = Query(default=None),
    lookback: int | None = Query(default=None, ge=10, le=500),
    source: str | None = Query(default=None),
    upper_deviation: float | None = Query(default=None, ge=0, le=10),
    lower_deviation: float | None = Query(default=None, ge=0, le=10),
    primary_only: bool = Query(
        default=True,
        description="Fast path: compute only the requested timeframe (admin chart default).",
    ),
) -> dict:
    # Optional query overrides for one-shot preview without saving
    if any(v is not None for v in (lookback, source, upper_deviation, lower_deviation, interval)):
        cfg = _effective_cfg()
        preview = RegressionConfig(
            source=source or cfg.source,
            lookback=lookback or cfg.lookback,
            upper_deviation=upper_deviation if upper_deviation is not None else cfg.upper_deviation,
            lower_deviation=lower_deviation if lower_deviation is not None else cfg.lower_deviation,
            channel_std=cfg.channel_std,
            timeframes=cfg.timeframes,
            channel_enabled=cfg.channel_enabled,
            show_regression_line=cfg.show_regression_line,
            show_channel=cfg.show_channel,
            signals_enabled=cfg.signals_enabled,
            active_timeframe=interval or cfg.active_timeframe,
            slope_normalize=cfg.slope_normalize,
            atr_period=cfg.atr_period,
            min_slope_norm=cfg.min_slope_norm,
            sideways_slope_norm=cfg.sideways_slope_norm,
            min_r_squared=cfg.min_r_squared,
            baseline_bias_frac=cfg.baseline_bias_frac,
            major_bearish_regime_bps=cfg.major_bearish_regime_bps,
            block_bullish_on_downtrend_regime=cfg.block_bullish_on_downtrend_regime,
        )
        st = current_status()
        sym = symbol or st.get("symbol") or "BTC/USDT"
        client = _client()
        primary_tf = preview.active_timeframe or "15m"
        try:
            primary = _build_tf_drawing(
                symbol=sym,
                interval=primary_tf,
                cfg=preview,
                client=client,
            )
            drawings = {primary_tf: primary}
            # Only expand other TFs when explicitly requested (slow path).
            if not primary_only:
                for tf in preview.timeframes or DEFAULT_REGRESSION_TIMEFRAMES:
                    if tf not in drawings:
                        drawings[tf] = _build_tf_drawing(symbol=sym, interval=tf, cfg=preview, client=client)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc
        # Never call _payload() here — that previously recomputed every TF a second time.
        return _envelope(
            sym=sym,
            primary=primary_tf,
            cfg=preview,
            primary_payload=primary,
            drawings=drawings,
            preview=True,
        )
    try:
        return _payload(symbol=symbol, interval=interval, primary_only=primary_only)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc


@router.get("/history")
async def regression_history(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=1000),
) -> dict:
    """Immutable confirmed signal snapshots + drawing frames for review (§5.5)."""
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    hist = load_history(limit=limit * 3)
    snaps = [
        s
        for s in hist.get("snapshots") or []
        if s.get("symbol") == sym and (interval is None or s.get("interval") == interval)
    ][-limit:]
    frames = [
        d
        for d in hist.get("drawings") or []
        if d.get("symbol") == sym and (interval is None or d.get("interval") == interval)
    ][-limit:]
    return {
        "ok": True,
        "module": "regression",
        "section": "5.5_regression_drawing_rules",
        "symbol": sym,
        "interval": interval,
        "signal_snapshots": snaps,
        "drawing_frames": frames,
        "rules": {
            "no_repaint_confirmed_signals": True,
            "no_future_data_leakage": True,
            "rolling_historical_window": True,
        },
        "note": "Confirmed snapshots keep original calculation/drawing data even after the rolling window advances",
    }


@router.get("/settings")
async def get_settings(_: None = Depends(require_admin)) -> dict:
    cfg = _effective_cfg()
    return {"ok": True, "module": "regression", "settings": cfg.as_dict(), "defaults": {
        "source": "close",
        "lookback": 100,
        "upper_deviation": 2.0,
        "lower_deviation": 2.0,
    }}


@router.post("/settings")
async def post_settings(body: RegressionSettingsBody, _: None = Depends(require_admin)) -> dict:
    cfg = _effective_cfg()
    data = body.model_dump(exclude_none=True)
    if "source" in data:
        src = str(data["source"]).strip().lower()
        if src not in SUPPORTED_REGRESSION_SOURCES:
            raise HTTPException(status_code=400, detail=f"unsupported_source:{src}")
        cfg.source = src
    if "lookback" in data:
        cfg.lookback = int(data["lookback"])
    if "upper_deviation" in data:
        cfg.upper_deviation = float(data["upper_deviation"])
    if "lower_deviation" in data:
        cfg.lower_deviation = float(data["lower_deviation"])
    if "channel_enabled" in data:
        cfg.channel_enabled = bool(data["channel_enabled"])
    if "show_regression_line" in data:
        cfg.show_regression_line = bool(data["show_regression_line"])
    if "show_channel" in data:
        cfg.show_channel = bool(data["show_channel"])
    if "signals_enabled" in data:
        cfg.signals_enabled = bool(data["signals_enabled"])
    if "active_timeframe" in data:
        cfg.active_timeframe = str(data["active_timeframe"])
    if "timeframes" in data and data["timeframes"]:
        cfg.timeframes = tuple(str(t) for t in data["timeframes"])
    if "slope_normalize" in data:
        sn = str(data["slope_normalize"]).strip().lower()
        if sn not in {"price_bps", "atr"}:
            raise HTTPException(status_code=400, detail=f"unsupported_slope_normalize:{sn}")
        cfg.slope_normalize = sn
    if "atr_period" in data:
        cfg.atr_period = int(data["atr_period"])
    if "min_slope_norm" in data:
        cfg.min_slope_norm = float(data["min_slope_norm"])
    if "sideways_slope_norm" in data:
        cfg.sideways_slope_norm = float(data["sideways_slope_norm"])
    if "min_r_squared" in data:
        cfg.min_r_squared = float(data["min_r_squared"])
    if "baseline_bias_frac" in data:
        cfg.baseline_bias_frac = float(data["baseline_bias_frac"])
    if "major_bearish_regime_bps" in data:
        cfg.major_bearish_regime_bps = float(data["major_bearish_regime_bps"])
    if "block_bullish_on_downtrend_regime" in data:
        cfg.block_bullish_on_downtrend_regime = bool(data["block_bullish_on_downtrend_regime"])
    # Keep legacy channel_std as mid of deviations for older consumers
    cfg.channel_std = (cfg.upper_deviation + cfg.lower_deviation) / 2.0
    saved = save_regression_settings(cfg)
    apply_regression_settings_to_bot(saved)
    return {
        "ok": True,
        "module": "regression",
        "saved": True,
        "settings": saved.as_dict(),
        "note": "Regression channel settings applied; drawings recompute on next cycle",
    }
