"""PRD §5 — Regression Trend Advanced Auto Drawing Engine.

§5.1 Linear Regression Trendline
§5.2 Automatic Regression Channel Drawing (upper / middle / lower)
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED_REGRESSION_SOURCES = ("close", "open", "hl2", "hlc3", "ohlc4")
DEFAULT_REGRESSION_TIMEFRAMES = ("5m", "15m", "1h")


@dataclass
class RegressionConfig:
    """§5.1/§5.2 defaults: Close, lookback 100, ± ±2.0σ."""

    source: str = "close"
    lookback: int = 100
    # §5.2 separate residual-std multipliers (channel follows central line)
    upper_deviation: float = 2.0
    lower_deviation: float = 2.0
    # Legacy single multiplier — kept in sync when loading older env
    channel_std: float = 2.0
    timeframes: tuple[str, ...] = field(default_factory=lambda: DEFAULT_REGRESSION_TIMEFRAMES)
    # Admin drawing / signal toggles (§5.2)
    channel_enabled: bool = True
    show_regression_line: bool = True
    show_channel: bool = True
    signals_enabled: bool = True
    active_timeframe: str = "5m"

    def normalized(self) -> RegressionConfig:
        src = (self.source or "close").strip().lower()
        if src not in SUPPORTED_REGRESSION_SOURCES:
            src = "close"
        # Prefer explicit upper/lower; fall back to channel_std if one side unset-like
        up = float(self.upper_deviation if self.upper_deviation is not None else self.channel_std)
        lo = float(self.lower_deviation if self.lower_deviation is not None else self.channel_std)
        tfs = tuple(self.timeframes) if self.timeframes else DEFAULT_REGRESSION_TIMEFRAMES
        tf = self.active_timeframe if self.active_timeframe in tfs else (tfs[0] if tfs else "5m")
        return RegressionConfig(
            source=src,
            lookback=max(3, int(self.lookback)),
            upper_deviation=max(0.0, up),
            lower_deviation=max(0.0, lo),
            channel_std=max(0.0, float(self.channel_std or up)),
            timeframes=tfs,
            channel_enabled=bool(self.channel_enabled),
            show_regression_line=bool(self.show_regression_line),
            show_channel=bool(self.show_channel),
            signals_enabled=bool(self.signals_enabled),
            active_timeframe=tf,
        )

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "source": c.source,
            "lookback": c.lookback,
            "upper_deviation": c.upper_deviation,
            "lower_deviation": c.lower_deviation,
            "channel_std": c.channel_std,
            "timeframes": list(c.timeframes),
            "channel_enabled": c.channel_enabled,
            "show_regression_line": c.show_regression_line,
            "show_channel": c.show_channel,
            "signals_enabled": c.signals_enabled,
            "active_timeframe": c.active_timeframe,
            "method": "least_squares_linear_regression",
        }


def _settings_path() -> Path:
    raw = os.getenv("REGRESSION_SETTINGS_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).resolve().parent / "regression_settings.json"


def load_regression_settings(base: RegressionConfig | None = None) -> RegressionConfig:
    """Merge persisted admin settings onto base/env defaults."""
    cfg = (base or RegressionConfig()).normalized()
    path = _settings_path()
    if not path.is_file():
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return cfg
    up = raw.get("upper_deviation", cfg.upper_deviation)
    lo = raw.get("lower_deviation", cfg.lower_deviation)
    # Backward compat: single channel_std in saved file
    if raw.get("upper_deviation") is None and raw.get("channel_std") is not None:
        up = raw.get("channel_std")
    if raw.get("lower_deviation") is None and raw.get("channel_std") is not None:
        lo = raw.get("channel_std")
    tfs = raw.get("timeframes") or list(cfg.timeframes)
    if isinstance(tfs, str):
        tfs = [t.strip() for t in tfs.split(",") if t.strip()]
    return RegressionConfig(
        source=str(raw.get("source") or cfg.source),
        lookback=int(raw.get("lookback") or cfg.lookback),
        upper_deviation=float(up),
        lower_deviation=float(lo),
        channel_std=float(raw.get("channel_std") if raw.get("channel_std") is not None else up),
        timeframes=tuple(tfs) or cfg.timeframes,
        channel_enabled=bool(raw.get("channel_enabled", cfg.channel_enabled)),
        show_regression_line=bool(raw.get("show_regression_line", cfg.show_regression_line)),
        show_channel=bool(raw.get("show_channel", cfg.show_channel)),
        signals_enabled=bool(raw.get("signals_enabled", cfg.signals_enabled)),
        active_timeframe=str(raw.get("active_timeframe") or cfg.active_timeframe),
    ).normalized()


def save_regression_settings(cfg: RegressionConfig) -> RegressionConfig:
    c = cfg.normalized()
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = c.as_dict()
    payload["updated_at"] = time.time()
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return c


def apply_regression_settings_to_bot(cfg: RegressionConfig) -> None:
    """Hot-apply admin settings onto the running bot config when available.

    SystemConfig may be frozen — mutate the nested RegressionConfig in place.
    """
    try:
        from spot_ta_bot.runtime_registry import get_bot
    except Exception:  # noqa: BLE001
        return
    bot = get_bot()
    if bot is None:
        return
    c = cfg.normalized()
    target = getattr(getattr(bot, "cfg", None), "regression", None)
    if target is None:
        return
    target.source = c.source
    target.lookback = c.lookback
    target.upper_deviation = c.upper_deviation
    target.lower_deviation = c.lower_deviation
    target.channel_std = c.channel_std
    target.timeframes = c.timeframes
    target.channel_enabled = c.channel_enabled
    target.show_regression_line = c.show_regression_line
    target.show_channel = c.show_channel
    target.signals_enabled = c.signals_enabled
    target.active_timeframe = c.active_timeframe
    if hasattr(bot, "backend") and hasattr(bot.backend, "regression"):
        bot.backend.regression.config = target
    if hasattr(bot, "analysis"):
        bot.analysis.regression_cfg = target


def _source_series(candles: list[dict[str, float]], source: str) -> list[float]:
    src = (source or "close").strip().lower()
    if src not in SUPPORTED_REGRESSION_SOURCES:
        src = "close"
    out: list[float] = []
    for c in candles:
        o = float(c["open"])
        h = float(c["high"])
        l = float(c["low"])
        cl = float(c["close"])
        if src == "open":
            out.append(o)
        elif src == "hl2":
            out.append((h + l) / 2.0)
        elif src == "hlc3":
            out.append((h + l + cl) / 3.0)
        elif src == "ohlc4":
            out.append((o + h + l + cl) / 4.0)
        else:
            out.append(cl)
    return out


def _ts_sec(candle: dict[str, float]) -> int:
    ts = float(candle.get("ts") or 0)
    return int(ts // 1000) if ts > 1e12 else int(ts)


def least_squares_linear_regression(ys: list[float]) -> dict[str, Any]:
    """Deterministic OLS: ŷ = b₀ + b₁x with x = candle index 0..n-1."""
    n = len(ys)
    if n < 3:
        last = ys[-1] if ys else 0.0
        return {
            "ok": False,
            "n": n,
            "intercept": last,
            "slope": 0.0,
            "r_squared": 0.0,
            "residual_std": 0.0,
            "predicted": list(ys),
            "residuals": [0.0] * n,
        }

    xs = list(range(n))
    mean_x = (n - 1) / 2.0
    mean_y = sum(ys) / n
    den = sum((x - mean_x) ** 2 for x in xs) or 1.0
    num = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = num / den
    intercept = mean_y - slope * mean_x

    predicted = [intercept + slope * x for x in xs]
    residuals = [y - yhat for y, yhat in zip(ys, predicted)]
    ss_res = sum(r * r for r in residuals)
    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    r_squared = 1.0 if ss_tot == 0 else max(0.0, min(1.0, 1.0 - (ss_res / ss_tot)))
    residual_std = (ss_res / n) ** 0.5

    return {
        "ok": True,
        "n": n,
        "intercept": intercept,
        "slope": slope,
        "r_squared": r_squared,
        "residual_std": residual_std,
        "predicted": predicted,
        "residuals": residuals,
        "mean_y": mean_y,
        "ss_res": ss_res,
        "ss_tot": ss_tot,
    }


def _trend_direction(slope: float, *, flat_eps: float = 1e-12) -> str:
    if slope > flat_eps:
        return "up"
    if slope < -flat_eps:
        return "down"
    return "flat"


def compute_regression(candles: list[dict[str, float]], cfg: RegressionConfig) -> dict[str, Any]:
    """§5.1 trendline + §5.2 three-line channel (upper / middle / lower).

    Upper/lower bands track the central OLS line at ± deviation × residual σ.
    """
    cfg = cfg.normalized()
    need = max(10, min(cfg.lookback, 20))
    base_config = cfg.as_dict()
    if len(candles) < need:
        return {
            "ready": False,
            "reason": "insufficient_candles",
            "section": "5.2_regression_channel",
            "config": base_config,
        }

    lookback = cfg.lookback
    window = candles[-lookback:]
    ys = _source_series(window, cfg.source)
    fit = least_squares_linear_regression(ys)
    n = int(fit["n"])
    b0 = float(fit["intercept"])
    b1 = float(fit["slope"])
    predicted = [float(v) for v in fit["predicted"]]
    resid_std = float(fit["residual_std"])
    r_squared = float(fit["r_squared"])

    up_w = cfg.upper_deviation
    lo_w = cfg.lower_deviation
    upper_series = [yhat + up_w * resid_std for yhat in predicted]
    lower_series = [yhat - lo_w * resid_std for yhat in predicted]

    y0, y1 = predicted[0], predicted[-1]
    upper0, upper1 = upper_series[0], upper_series[-1]
    lower0, lower1 = lower_series[0], lower_series[-1]

    last_price = float(window[-1]["close"])
    last_source = ys[-1]
    yhat_last = predicted[-1]
    distance = last_source - yhat_last
    distance_pct = (distance / yhat_last * 100.0) if yhat_last else 0.0
    distance_bps = distance_pct * 100.0

    # Asymmetric channel position: +1 at upper band, -1 at lower band
    if last_source >= yhat_last:
        half = (up_w * resid_std) or 1e-12
        pos = (last_source - yhat_last) / half
    else:
        half = (lo_w * resid_std) or 1e-12
        pos = (last_source - yhat_last) / half
    trend = _trend_direction(b1)

    middle_points: list[dict[str, Any]] = []
    upper_points: list[dict[str, Any]] = []
    lower_points: list[dict[str, Any]] = []
    for i, c in enumerate(window):
        t = _ts_sec(c)
        middle_points.append(
            {
                "time": t,
                "x": i,
                "value": predicted[i],
                "source": ys[i],
                "residual": ys[i] - predicted[i],
            }
        )
        upper_points.append({"time": t, "x": i, "value": upper_series[i]})
        lower_points.append({"time": t, "x": i, "value": lower_series[i]})

    channel_block = {
        "enabled": cfg.channel_enabled,
        "upper_deviation": up_w,
        "lower_deviation": lo_w,
        "residual_std": resid_std,
        "upper_start": upper0,
        "upper_end": upper1,
        "lower_start": lower0,
        "lower_end": lower1,
        "middle_start": y0,
        "middle_end": y1,
        "std": resid_std,  # legacy
        "std_mult": cfg.channel_std,  # legacy
        "points": {
            "upper": upper_points,
            "middle": middle_points,
            "lower": lower_points,
        },
    }

    return {
        "ready": True,
        "section": "5.2_regression_channel",
        "sections": ["5.1_linear_regression_trendline", "5.2_regression_channel"],
        "method": "least_squares_linear_regression",
        "formula": "y_hat = b0 + b1 * x ; upper = y_hat + u*σ ; lower = y_hat - l*σ",
        "config": base_config,
        "lookback": n,
        "window_start_ts": _ts_sec(window[0]),
        "window_end_ts": _ts_sec(window[-1]),
        "intercept": b0,
        "slope": b1,
        "b0": b0,
        "b1": b1,
        "r_squared": r_squared,
        "residual_std": resid_std,
        "regression_line": {
            "start": y0,
            "end": y1,
            "points": middle_points,
        },
        "regression_channel": channel_block,
        "trend": trend,
        "trend_direction": trend,
        "distance_to_regression": {
            "absolute": distance,
            "pct": distance_pct,
            "bps": distance_bps,
            "price": last_price,
            "source_value": last_source,
            "predicted": yhat_last,
            "upper": upper_series[-1],
            "lower": lower_series[-1],
        },
        "slope_bps_per_bar": (b1 / last_source * 10_000) if last_source else 0.0,
        "trendline": {"start": y0, "end": y1},
        "channel": channel_block,
        "price": last_price,
        "channel_position": pos,
        "near_lower": pos <= -0.7,
        "near_upper": pos >= 0.7,
        "signals_enabled": cfg.signals_enabled,
        "visibility": {
            "regression_line": cfg.show_regression_line,
            "channel": cfg.show_channel and cfg.channel_enabled,
            "channel_enabled": cfg.channel_enabled,
        },
        "auto_drawing": {
            "continuous": True,
            "static_line": False,
            "recomputed_each_cycle": True,
            "candle_index_basis": "window_0_to_n_minus_1",
            "point_count": len(middle_points),
            "channel_lines": 3,
        },
    }


def regression_drawing_overlay(candles: list[dict[str, float]], cfg: RegressionConfig) -> dict[str, Any]:
    """Chart-ready three-line channel from the same compute path (deterministic)."""
    cfg = cfg.normalized()
    reg = compute_regression(candles, cfg)
    if not reg.get("ready"):
        return {"ready": False, "trend": None, "lines": {}, "metrics": {}, "visibility": {}}

    ch = reg.get("regression_channel") or reg.get("channel") or {}
    pts = ch.get("points") or {}
    middle = pts.get("middle") or (reg.get("regression_line") or {}).get("points") or []
    upper = pts.get("upper") or []
    lower = pts.get("lower") or []

    show_line = bool(cfg.show_regression_line)
    show_channel = bool(cfg.channel_enabled and cfg.show_channel)

    def _line(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"time": p["time"], "value": p["value"]} for p in points]

    lines: dict[str, list[dict[str, Any]]] = {
        "regression": _line(middle) if show_line else [],
        "middle": _line(middle) if show_line else [],
        "channel_upper": _line(upper) if show_channel else [],
        "channel_lower": _line(lower) if show_channel else [],
    }

    return {
        "ready": True,
        "section": reg.get("section"),
        "sections": reg.get("sections"),
        "trend": reg.get("trend"),
        "slope_bps_per_bar": reg.get("slope_bps_per_bar"),
        "metrics": {
            "b0": reg.get("b0"),
            "b1": reg.get("b1"),
            "r_squared": reg.get("r_squared"),
            "residual_std": reg.get("residual_std"),
            "upper_deviation": cfg.upper_deviation,
            "lower_deviation": cfg.lower_deviation,
            "distance_to_regression": reg.get("distance_to_regression"),
            "formula": reg.get("formula"),
            "lookback": reg.get("lookback"),
            "source": cfg.source,
        },
        "visibility": reg.get("visibility"),
        "auto_drawing": reg.get("auto_drawing"),
        "lines": lines,
        "raw": reg,
    }
