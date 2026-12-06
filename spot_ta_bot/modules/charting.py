"""Professional charting data (PRD §4) — consistent OHLCV + closed-candle signals."""

from __future__ import annotations

import os
import time
from typing import Any

from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.analysis.regression import (
    RegressionConfig,
    compute_regression,
    regression_drawing_overlay,
)
from spot_ta_bot.modules.market.engine import MarketEngine
from spot_ta_bot.runtime_registry import get_bot

SUPPORTED_TIMEFRAMES = ("1m", "3m", "5m", "15m", "30m", "1h", "4h", "1d")
CHART_TYPES = ("candlestick", "line", "volume")


def intrabar_strategy_enabled() -> bool:
    raw = os.getenv("INTRABAR_STRATEGY_ENABLED")
    if raw is None:
        return False
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def split_closed_and_forming(candles: list[dict[str, float]]) -> tuple[list[dict[str, float]], dict[str, float] | None]:
    """Binance's latest kline is typically unfinished — keep it for live monitoring only."""
    if not candles:
        return [], None
    if len(candles) == 1:
        return [], dict(candles[0])
    return [dict(c) for c in candles[:-1]], dict(candles[-1])


def _ts_sec(candle: dict[str, float]) -> int:
    ts = float(candle.get("ts") or 0)
    # Binance kline open time is ms
    return int(ts // 1000) if ts > 1e12 else int(ts)


def _ohlc_series(candles: list[dict[str, float]]) -> list[dict[str, Any]]:
    return [
        {
            "time": _ts_sec(c),
            "open": float(c["open"]),
            "high": float(c["high"]),
            "low": float(c["low"]),
            "close": float(c["close"]),
        }
        for c in candles
    ]


def _line_series(candles: list[dict[str, float]]) -> list[dict[str, Any]]:
    return [{"time": _ts_sec(c), "value": float(c["close"])} for c in candles]


def _volume_series(candles: list[dict[str, float]]) -> list[dict[str, Any]]:
    out = []
    for c in candles:
        o, cl = float(c["open"]), float(c["close"])
        out.append(
            {
                "time": _ts_sec(c),
                "value": float(c.get("volume") or 0),
                "color": "rgba(47,158,123,0.55)" if cl >= o else "rgba(214,69,69,0.55)",
            }
        )
    return out


def _indicator_overlay(candles: list[dict[str, float]], key: str, cfg: IndicatorConfig) -> list[dict[str, Any]]:
    ind = compute_indicators(candles, cfg)
    series = (ind.get("series") or {}).get(key) or []
    # series arrays align with candles
    out: list[dict[str, Any]] = []
    for c, v in zip(candles, series):
        if v is None:
            continue
        out.append({"time": _ts_sec(c), "value": float(v)})
    # fallback: only last value known
    if not out and (ind.get("values") or {}).get(key) is not None:
        out.append({"time": _ts_sec(candles[-1]), "value": float(ind["values"][key])})
    return out


def _full_indicator_series(candles: list[dict[str, float]], cfg: IndicatorConfig) -> dict[str, list[dict[str, Any]]]:
    """Build overlays from the same OHLCV used for analysis (closed set)."""
    ind = compute_indicators(candles, cfg)
    values_history: dict[str, list[dict[str, Any]]] = {
        "ema_fast": [],
        "ema_slow": [],
        "ema_9": [],
        "ema_20": [],
        "ema_50": [],
        "ema_200": [],
        "rsi": [],
        "bb_mid": [],
        "bb_upper": [],
        "bb_lower": [],
    }
    # recompute series via compute_indicators internals exposed as series if present
    series = ind.get("series") or {}
    # Alias map: UI expects ema_9/20 while series may use ema_fast/slow.
    alias = {
        "ema_9": ("ema_9", "ema_fast"),
        "ema_20": ("ema_20", "ema_slow"),
        "ema_fast": ("ema_fast", "ema_9"),
        "ema_slow": ("ema_slow", "ema_20"),
    }
    for key in values_history:
        arr = None
        for cand in alias.get(key, (key,)):
            arr = series.get(cand)
            if arr:
                break
        if not arr:
            continue
        for c, v in zip(candles, arr):
            if v is None:
                continue
            values_history[key].append({"time": _ts_sec(c), "value": float(v)})
    # If series missing, synthesize by rolling windows would be heavy — use last values only as point
    if not any(values_history.values()):
        vals = ind.get("values") or {}
        t = _ts_sec(candles[-1]) if candles else int(time.time())
        for key in values_history:
            if vals.get(key) is not None:
                values_history[key] = [{"time": t, "value": float(vals[key])}]
    return {
        "ema_fast": values_history["ema_fast"] or values_history["ema_9"],
        "ema_slow": values_history["ema_slow"] or values_history["ema_20"],
        "ema_9": values_history["ema_9"] or values_history["ema_fast"],
        "ema_20": values_history["ema_20"] or values_history["ema_slow"],
        "ema_50": values_history["ema_50"],
        "ema_200": values_history["ema_200"],
        "bollinger_mid": values_history["bb_mid"],
        "bollinger_upper": values_history["bb_upper"],
        "bollinger_lower": values_history["bb_lower"],
        "values": ind.get("values") or {},
        "ready": bool(ind.get("ready")),
    }


def _regression_overlay(candles: list[dict[str, float]], cfg: RegressionConfig) -> dict[str, Any]:
    """§5.1 auto-drawing: continuous OLS trendline series (same math as signals)."""
    return regression_drawing_overlay(candles, cfg)


def _support_resistance(candles: list[dict[str, float]]) -> dict[str, Any]:
    if len(candles) < 20:
        return {"supports": [], "resistances": [], "zones": [], "markers": []}
    last = float(candles[-1]["close"])
    snap = MarketEngine().evaluate(
        symbol="chart",
        candles=candles,
        order_book={"mid": last, "best_bid": last * 0.999, "best_ask": last * 1.001, "spread_bps": 2.0},
        ticker={"last": last},
    )
    sr = snap.support_resistance or {}
    drawings = sr.get("drawings") or (snap.market_structure or {}).get("drawings") or {}
    supports = list(sr.get("supports") or drawings.get("supports") or [])
    resistances = list(sr.get("resistances") or drawings.get("resistances") or [])
    if not supports and sr.get("support") is not None:
        supports = [float(sr["support"])]
    if not resistances and sr.get("resistance") is not None:
        resistances = [float(sr["resistance"])]
    return {
        "supports": supports,
        "resistances": resistances,
        "support_zones": sr.get("support_zones") or [],
        "resistance_zones": sr.get("resistance_zones") or [],
        "zones": drawings.get("zones") or [],
        "markers": drawings.get("markers") or [],
        "structure": (snap.structure or {}).get("trend"),
        "market_structure": {
            "trend": (snap.structure or {}).get("trend"),
            "bos": (snap.market_structure or {}).get("bos") or [],
            "choch": (snap.market_structure or {}).get("choch") or [],
            "breakouts": (snap.market_structure or {}).get("breakouts") or [],
            "retests": (snap.market_structure or {}).get("retests") or [],
            "fake_breakouts": (snap.market_structure or {}).get("fake_breakouts") or [],
            "rules": (snap.market_structure or {}).get("rules"),
            "section": "7_automatic_market_structure_analysis",
        },
    }


def _trade_overlays() -> dict[str, Any]:
    bot = get_bot()
    markers: list[dict[str, Any]] = []
    price_lines: list[dict[str, Any]] = []
    if bot is None:
        return {"markers": markers, "price_lines": price_lines, "open_position": None}
    for fill in bot.execution.portfolio.fills[-100:]:
        side = fill.get("side")
        ts = float(fill.get("ts") or 0)
        t = int(ts) if ts < 1e12 else int(ts // 1000)
        markers.append(
            {
                "time": t,
                "position": "belowBar" if side == "buy" else "aboveBar",
                "color": "#2f9e7b" if side == "buy" else "#d64545",
                "shape": "arrowUp" if side == "buy" else "arrowDown",
                "text": f"{side} @ {fill.get('price')}",
            }
        )
    pos = bot.execution.portfolio.position
    open_pos = None
    if pos:
        open_pos = {
            "symbol": pos.symbol,
            "entry_px": pos.entry_px,
            "stop_px": pos.stop_px,
            "take_px": pos.take_px,
            "qty": pos.qty,
        }
        price_lines.extend(
            [
                {"id": "entry", "price": pos.entry_px, "color": "#3d8bfd", "title": "Entry"},
                {"id": "stop_loss", "price": pos.stop_px, "color": "#d64545", "title": "Stop Loss"},
                {"id": "take_profit", "price": pos.take_px, "color": "#2f9e7b", "title": "Take Profit"},
            ]
        )
    return {"markers": markers, "price_lines": price_lines, "open_position": open_pos}


_CHART_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_CHART_CACHE_TTL_SEC = float(os.getenv("CHART_CACHE_TTL_SEC") or 20.0)


def build_chart(
    *,
    symbol: str,
    interval: str = "15m",
    limit: int = 300,
    chart_type: str = "candlestick",
    client: BinancePublicClient | None = None,
    indicator_cfg: IndicatorConfig | None = None,
    regression_cfg: RegressionConfig | None = None,
) -> dict[str, Any]:
    if interval not in SUPPORTED_TIMEFRAMES:
        raise ValueError(f"unsupported_timeframe:{interval}")
    if chart_type not in CHART_TYPES:
        chart_type = "candlestick"
    limit = max(50, min(int(limit), 1000))
    cache_key = f"{symbol.upper()}|{interval}|{limit}|{chart_type}"
    now = time.time()
    hit = _CHART_CACHE.get(cache_key)
    if hit and (now - hit[0]) <= max(5.0, _CHART_CACHE_TTL_SEC):
        cached = dict(hit[1])
        cached["cached"] = True
        cached["cache_age_sec"] = round(now - hit[0], 2)
        return cached

    client = client or BinancePublicClient()
    ind_cfg = indicator_cfg or IndicatorConfig()
    reg_cfg = regression_cfg or RegressionConfig()

    raw = client.fetch_klines(symbol, interval=interval, limit=limit)
    closed, forming = split_closed_and_forming(raw)
    use_intrabar = intrabar_strategy_enabled()
    analysis_candles = raw if use_intrabar else closed
    if not analysis_candles:
        analysis_candles = closed or raw

    # Indicators / regression / S/R from consistent analysis OHLCV set
    overlays = _full_indicator_series(analysis_candles, ind_cfg)
    regression = _regression_overlay(analysis_candles, reg_cfg)
    sr = _support_resistance(analysis_candles)
    trades = _trade_overlays()

    # Confirmed signal snapshot uses closed candles only (unless intrabar enabled)
    confirmed_ind = compute_indicators(closed, ind_cfg) if closed else {"ready": False}
    confirmed_reg = compute_regression(closed, reg_cfg) if closed else {"ready": False}

    forming_payload = None
    if forming:
        forming_payload = {
            "time": _ts_sec(forming),
            "open": float(forming["open"]),
            "high": float(forming["high"]),
            "low": float(forming["low"]),
            "close": float(forming["close"]),
            "volume": float(forming.get("volume") or 0),
            "note": "unfinished_candle_live_monitoring_only",
        }

    display_candles = closed + ([forming] if forming else [])
    return {
        "ok": True,
        "section": "4_professional_charting",
        "symbol": symbol,
        "interval": interval,
        "chart_type": chart_type,
        "supported_timeframes": list(SUPPORTED_TIMEFRAMES),
        "supported_chart_types": list(CHART_TYPES),
        "candle_count_raw": len(raw),
        "candle_count_closed": len(closed),
        "candlestick": _ohlc_series(display_candles),
        "line": _line_series(display_candles),
        "volume": _volume_series(display_candles),
        "forming_candle": forming_payload,
        "indicators": overlays,
        "regression_channel": regression,
        "support_resistance": sr,
        "market_structure": sr.get("market_structure") or {},
        "structure_markers": sr.get("markers") or [],
        "trade_markers": trades["markers"],
        "price_lines": trades["price_lines"],
        "open_position": trades["open_position"],
        "signal_policy": {
            "confirmed_from_closed_candles_only": not use_intrabar,
            "intrabar_strategy_enabled": use_intrabar,
            "confirmed_indicators_ready": bool(confirmed_ind.get("ready")),
            "confirmed_regression_ready": bool(confirmed_reg.get("ready")),
            "confirmed_indicator_values": confirmed_ind.get("values") or {},
            "confirmed_regression_trend": confirmed_reg.get("trend"),
            "confirmed_pivots_only": True,
            "note": "Unfinished candle may update live view but must not create confirmed signals unless intrabar strategy is enabled. Structure pivots confirm only after left+right candles exist.",
        },
        "features": [
            "candlestick",
            "line",
            "volume",
            "multiple_timeframes",
            "zoom",
            "crosshair",
            "price_scale",
            "time_scale",
            "historical_loading",
            "indicator_overlays",
            "regression_channel",
            "market_structure_sr_zones",
            "bos_choch_markers",
            "support_resistance",
            "buy_sell_markers",
            "entry_sl_tp_lines",
            "trade_history_markers",
        ],
        "api_monitor": client.monitor.as_dict(),
        "generated_at": time.time(),
        "cached": False,
    }
    _CHART_CACHE[cache_key] = (time.time(), dict(payload))
    # Bound cache size (keep newest-ish by clearing oldest half when huge).
    if len(_CHART_CACHE) > 64:
        oldest = sorted(_CHART_CACHE.items(), key=lambda kv: kv[1][0])[:32]
        for k, _ in oldest:
            _CHART_CACHE.pop(k, None)
    return payload


def analysis_candles_for_signals(candles: list[dict[str, float]]) -> list[dict[str, float]]:
    """Shared helper for strategy pipeline: closed candles unless intrabar enabled."""
    if intrabar_strategy_enabled():
        return candles
    closed, _forming = split_closed_and_forming(candles)
    return closed if closed else candles
