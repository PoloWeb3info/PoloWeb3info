"""Admin Panel §5 — Regression Trend Advanced Auto Drawing Engine."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query

from spot_ta_bot.admin.deps import current_status, require_admin
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.regression import (
    DEFAULT_REGRESSION_TIMEFRAMES,
    RegressionConfig,
    compute_regression,
    regression_drawing_overlay,
)
from spot_ta_bot.modules.charting import analysis_candles_for_signals, split_closed_and_forming
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/regression", tags=["Admin: Regression Trend Engine"])


def _cfg_from_bot() -> RegressionConfig:
    bot = get_bot()
    if bot is not None:
        return bot.cfg.regression
    return RegressionConfig()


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
    return {
        "interval": interval,
        "candle_count_raw": len(raw),
        "candle_count_closed": len(closed),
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
        "trendline": reg.get("trendline"),
        "channel": reg.get("channel"),
        "lines": overlay.get("lines") or {},
        "auto_drawing": reg.get("auto_drawing"),
        "metrics": overlay.get("metrics") or {},
        "signal_candles_closed_only": True,
    }


@router.get("/")
async def regression(
    _: None = Depends(require_admin),
    symbol: str | None = Query(default=None),
    interval: str | None = Query(default=None),
    lookback: int | None = Query(default=None, ge=10, le=500),
    source: str | None = Query(default=None),
) -> dict:
    st = current_status()
    sym = symbol or st.get("symbol") or "BTC/USDT"
    cfg = _cfg_from_bot()
    if lookback is not None:
        cfg = RegressionConfig(
            source=source or cfg.source,
            lookback=lookback,
            channel_std=cfg.channel_std,
            timeframes=cfg.timeframes,
        )
    elif source:
        cfg = RegressionConfig(
            source=source,
            lookback=cfg.lookback,
            channel_std=cfg.channel_std,
            timeframes=cfg.timeframes,
        )

    tfs = list(cfg.timeframes) if cfg.timeframes else list(DEFAULT_REGRESSION_TIMEFRAMES)
    primary = interval or (st.get("kline_interval") or tfs[0])
    if primary not in tfs:
        # Allow primary even if outside default list (e.g. chart TF), still compute it
        pass

    client = _client()
    try:
        drawings: dict[str, dict] = {}
        for tf in tfs:
            drawings[tf] = _build_tf_drawing(symbol=sym, interval=tf, cfg=cfg, client=client)
        if primary not in drawings:
            drawings[primary] = _build_tf_drawing(symbol=sym, interval=primary, cfg=cfg, client=client)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=502, detail=str(exc)[:300]) from exc

    primary_payload = drawings.get(primary) or next(iter(drawings.values()))
    live_status_reg = (st.get("analysis") or {}).get("regression") or {}

    return {
        "module": "regression",
        "ok": True,
        "title": "Regression Trend — Advanced Auto Drawing Engine",
        "section": "5.1_linear_regression_trendline",
        "symbol": sym,
        "primary_interval": primary,
        "defaults": {
            "source": "close",
            "lookback": 100,
            "timeframes": list(DEFAULT_REGRESSION_TIMEFRAMES),
            "calculation": "least_squares_linear_regression",
            "formula": "y_hat = b0 + b1 * x",
        },
        "config": {
            "source": cfg.source,
            "lookback": cfg.lookback,
            "channel_std": cfg.channel_std,
            "timeframes": tfs,
            "method": "least_squares_linear_regression",
        },
        "primary": primary_payload,
        "drawings_by_timeframe": drawings,
        "runtime_status_regression": {
            "trend": live_status_reg.get("trend"),
            "slope_bps_per_bar": live_status_reg.get("slope_bps_per_bar"),
            "trendline": live_status_reg.get("trendline"),
            "channel": live_status_reg.get("channel"),
            "channel_position": live_status_reg.get("channel_position"),
            "b0": live_status_reg.get("b0") or live_status_reg.get("intercept"),
            "b1": live_status_reg.get("b1") or live_status_reg.get("slope"),
            "r_squared": live_status_reg.get("r_squared"),
            "residual_std": live_status_reg.get("residual_std"),
            "distance_to_regression": live_status_reg.get("distance_to_regression"),
        },
        "features": [
            "linear_regression_trendline",
            "least_squares",
            "configurable_lookback",
            "close_source_default",
            "auto_drawing_continuous_update",
            "slope_intercept",
            "r_squared",
            "residual_std",
            "distance_price_to_line",
            "deterministic_candle_indexing",
            "multi_timeframe_5m_15m_1h",
        ],
        # Convenience aliases for older panel consumers
        "trend": primary_payload.get("trend"),
        "slope_bps_per_bar": primary_payload.get("slope_bps_per_bar"),
        "trendline": primary_payload.get("trendline"),
        "channel": primary_payload.get("channel"),
        "b0": primary_payload.get("b0"),
        "b1": primary_payload.get("b1"),
        "r_squared": primary_payload.get("r_squared"),
        "residual_std": primary_payload.get("residual_std"),
        "distance_to_regression": primary_payload.get("distance_to_regression"),
        "lines": primary_payload.get("lines"),
    }
