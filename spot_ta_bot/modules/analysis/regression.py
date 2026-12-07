"""PRD §5 — Regression Trend Advanced Auto Drawing Engine.

§5.1 Linear Regression Trendline
§5.2 Automatic Regression Channel Drawing (upper / middle / lower)
§5.3 Automatic Regression Trend Analysis (bullish / bearish / sideways)
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED_REGRESSION_SOURCES = ("close", "open", "hl2", "hlc3", "ohlc4")
DEFAULT_REGRESSION_TIMEFRAMES = ("15m", "1h", "5m")
REGRESSION_CLASSIFICATIONS = ("bullish", "bearish", "sideways")


@dataclass
class RegressionConfig:
    """§5.1–§5.3 defaults: Close, lookback 100, channel ±2.0σ, classified trends."""

    source: str = "close"
    lookback: int = 100
    upper_deviation: float = 2.0
    lower_deviation: float = 2.0
    channel_std: float = 2.0
    timeframes: tuple[str, ...] = field(default_factory=lambda: DEFAULT_REGRESSION_TIMEFRAMES)
    channel_enabled: bool = True
    show_regression_line: bool = True
    show_channel: bool = True
    signals_enabled: bool = True
    active_timeframe: str = "15m"
    # §5.3 — never classify on raw slope alone (VBR-hardened defaults)
    slope_normalize: str = "price_bps"  # price_bps | atr
    atr_period: int = 14
    min_slope_norm: float = 2.0  # was 1.5 — fewer weak “bullish” labels
    sideways_slope_norm: float = 1.0  # was 0.75 — mild drift stays sideways
    min_r_squared: float = 0.45  # was 0.20 — require real fit quality
    baseline_bias_frac: float = 0.55
    major_bearish_regime_bps: float = -80.0
    block_bullish_on_downtrend_regime: bool = True
    # Reject bullish when price is extended into the upper channel (chase filter)
    max_bullish_channel_position: float = 0.85  # 0=lower, 1=upper; >0.85 → sideways/extended

    def normalized(self) -> "RegressionConfig":
        src = (self.source or "close").strip().lower()
        if src not in SUPPORTED_REGRESSION_SOURCES:
            src = "close"
        up = float(self.upper_deviation if self.upper_deviation is not None else self.channel_std)
        lo = float(self.lower_deviation if self.lower_deviation is not None else self.channel_std)
        tfs = tuple(self.timeframes) if self.timeframes else DEFAULT_REGRESSION_TIMEFRAMES
        tf = self.active_timeframe if self.active_timeframe in tfs else (tfs[0] if tfs else "5m")
        norm = (self.slope_normalize or "price_bps").strip().lower()
        if norm not in {"price_bps", "atr"}:
            norm = "price_bps"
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
            slope_normalize=norm,
            atr_period=max(2, int(self.atr_period)),
            min_slope_norm=max(0.0, float(self.min_slope_norm)),
            sideways_slope_norm=max(0.0, float(self.sideways_slope_norm)),
            min_r_squared=min(1.0, max(0.0, float(self.min_r_squared))),
            baseline_bias_frac=min(1.0, max(0.5, float(self.baseline_bias_frac))),
            major_bearish_regime_bps=float(self.major_bearish_regime_bps),
            block_bullish_on_downtrend_regime=bool(self.block_bullish_on_downtrend_regime),
            max_bullish_channel_position=min(
                1.0, max(0.5, float(getattr(self, "max_bullish_channel_position", 0.85) or 0.85))
            ),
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
            "slope_normalize": c.slope_normalize,
            "atr_period": c.atr_period,
            "min_slope_norm": c.min_slope_norm,
            "sideways_slope_norm": c.sideways_slope_norm,
            "min_r_squared": c.min_r_squared,
            "baseline_bias_frac": c.baseline_bias_frac,
            "major_bearish_regime_bps": c.major_bearish_regime_bps,
            "block_bullish_on_downtrend_regime": c.block_bullish_on_downtrend_regime,
            "max_bullish_channel_position": c.max_bullish_channel_position,
            "method": "least_squares_linear_regression",
            "professional_notes": [
                "min_r_squared 0.45 + min_slope_norm 2.0 for quality bullish labels",
                "baseline_bias_frac enforced for generally_above/below",
                "extended upper-channel position blocks bullish chase entries",
            ],
        }


def _settings_path() -> Path:
    raw = os.getenv("REGRESSION_SETTINGS_PATH") or os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
    return Path(raw).resolve().parent / "regression_settings.json"


def apply_professional_regression_upgrade(cfg: RegressionConfig, *, force: bool = False) -> RegressionConfig:
    """One-shot VBR-hardened regression defaults (quality bullish labels, less chase)."""
    enabled = (os.getenv("REG_PROFESSIONAL_UPGRADE") or "1").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not enabled and not force:
        return cfg

    path = _settings_path()
    raw: dict[str, Any] = {}
    if path.is_file():
        try:
            loaded = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            raw = {}
    if raw.get("professional_upgrade_v1") and not force:
        return cfg

    c = cfg.normalized()
    # Raise floors; keep lookback / σ / source / enable toggles if admin already set them
    c.min_r_squared = max(float(c.min_r_squared or 0), 0.45)
    c.min_slope_norm = max(float(c.min_slope_norm or 0), 2.0)
    c.sideways_slope_norm = max(float(c.sideways_slope_norm or 0), 1.0)
    c.baseline_bias_frac = max(float(c.baseline_bias_frac or 0.55), 0.55)
    c.block_bullish_on_downtrend_regime = True
    c.max_bullish_channel_position = min(float(getattr(c, "max_bullish_channel_position", 0.85) or 0.85), 0.85)
    # Only force channel/signals on for fresh installs — respect admin off toggles
    if not raw:
        c.signals_enabled = True
        c.channel_enabled = True

    saved = save_regression_settings(c)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            payload["professional_upgrade_v1"] = True
            payload["professional_upgrade_note"] = (
                "min_r²≥0.45, min_slope≥2.0, sideways≥1.0, baseline bias enforced, no upper-chase bullish"
            )
            path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return saved


def load_regression_settings(base: RegressionConfig | None = None) -> RegressionConfig:
    cfg = (base or RegressionConfig()).normalized()
    path = _settings_path()
    if not path.is_file():
        return apply_professional_regression_upgrade(cfg)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return apply_professional_regression_upgrade(cfg)
    up = raw.get("upper_deviation", cfg.upper_deviation)
    lo = raw.get("lower_deviation", cfg.lower_deviation)
    if raw.get("upper_deviation") is None and raw.get("channel_std") is not None:
        up = raw.get("channel_std")
    if raw.get("lower_deviation") is None and raw.get("channel_std") is not None:
        lo = raw.get("channel_std")
    tfs = raw.get("timeframes") or list(cfg.timeframes)
    if isinstance(tfs, str):
        tfs = [t.strip() for t in tfs.split(",") if t.strip()]
    merged = RegressionConfig(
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
        slope_normalize=str(raw.get("slope_normalize") or cfg.slope_normalize),
        atr_period=int(raw.get("atr_period") or cfg.atr_period),
        min_slope_norm=float(raw.get("min_slope_norm") if raw.get("min_slope_norm") is not None else cfg.min_slope_norm),
        sideways_slope_norm=float(
            raw.get("sideways_slope_norm") if raw.get("sideways_slope_norm") is not None else cfg.sideways_slope_norm
        ),
        min_r_squared=float(raw.get("min_r_squared") if raw.get("min_r_squared") is not None else cfg.min_r_squared),
        baseline_bias_frac=float(
            raw.get("baseline_bias_frac") if raw.get("baseline_bias_frac") is not None else cfg.baseline_bias_frac
        ),
        major_bearish_regime_bps=float(
            raw.get("major_bearish_regime_bps")
            if raw.get("major_bearish_regime_bps") is not None
            else cfg.major_bearish_regime_bps
        ),
        block_bullish_on_downtrend_regime=bool(
            raw.get("block_bullish_on_downtrend_regime", cfg.block_bullish_on_downtrend_regime)
        ),
        max_bullish_channel_position=float(
            raw.get("max_bullish_channel_position")
            if raw.get("max_bullish_channel_position") is not None
            else getattr(cfg, "max_bullish_channel_position", 0.85)
        ),
    ).normalized()
    return apply_professional_regression_upgrade(merged)


def save_regression_settings(cfg: RegressionConfig) -> RegressionConfig:
    c = cfg.normalized()
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = c.as_dict()
    payload["updated_at"] = time.time()
    if path.is_file():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(old, dict) and old.get("professional_upgrade_v1"):
                payload["professional_upgrade_v1"] = True
                if old.get("professional_upgrade_note"):
                    payload["professional_upgrade_note"] = old["professional_upgrade_note"]
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return c


def apply_regression_settings_to_bot(cfg: RegressionConfig) -> None:
    """Hot-apply admin settings; mutate nested RegressionConfig (SystemConfig may be frozen)."""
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
    for key, val in c.as_dict().items():
        if key == "method":
            continue
        if key == "timeframes":
            setattr(target, key, tuple(val))
        elif hasattr(target, key):
            setattr(target, key, val)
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


def _atr_value(candles: list[dict[str, float]], period: int) -> float:
    if len(candles) < 2:
        return 0.0
    trs: list[float] = []
    for i in range(1, len(candles)):
        h = float(candles[i]["high"])
        l = float(candles[i]["low"])
        prev_c = float(candles[i - 1]["close"])
        trs.append(max(h - l, abs(h - prev_c), abs(l - prev_c)))
    if not trs:
        return 0.0
    use = trs[-max(1, period) :]
    return sum(use) / len(use)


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


def classify_regression_trend(
    *,
    slope: float,
    r_squared: float,
    source_values: list[float],
    predicted: list[float],
    candles: list[dict[str, float]],
    cfg: RegressionConfig,
    market_regime: str | None = None,
    residual_std: float = 0.0,
) -> dict[str, Any]:
    """§5.3 bullish / bearish / sideways — slope normalized by price or ATR."""
    cfg = cfg.normalized()
    n = len(source_values)
    price = float(source_values[-1]) if source_values else 0.0
    atr = _atr_value(candles, cfg.atr_period)
    slope_bps = (slope / price * 10_000) if price else 0.0
    slope_atr = (slope / atr) if atr else 0.0
    if cfg.slope_normalize == "atr":
        slope_norm = slope_atr
        norm_unit = "atr_per_bar"
    else:
        slope_norm = slope_bps
        norm_unit = "bps_per_bar"

    above = sum(1 for y, yhat in zip(source_values, predicted) if y > yhat)
    below = sum(1 for y, yhat in zip(source_values, predicted) if y < yhat)
    on_or_above = sum(1 for y, yhat in zip(source_values, predicted) if y >= yhat)
    on_or_below = sum(1 for y, yhat in zip(source_values, predicted) if y <= yhat)
    frac_above = above / n if n else 0.5
    frac_below = below / n if n else 0.5
    mean_resid = (sum(y - yhat for y, yhat in zip(source_values, predicted)) / n) if n else 0.0
    price_ref = float(source_values[-1]) if source_values else 0.0
    eps = max(abs(price_ref) * 1e-9, 1e-12)
    frac_on_above = on_or_above / n if n else 0.5
    frac_on_below = on_or_below / n if n else 0.5
    hug_tol = max(float(residual_std) * 0.05, abs(price_ref) * 1e-8, eps)
    hugging_line = abs(mean_resid) <= hug_tol
    bias = float(cfg.baseline_bias_frac)
    # Enforce baseline_bias_frac when price is skewed off the line; hugs still count as baseline support.
    if hugging_line:
        generally_above = mean_resid >= -hug_tol
        generally_below = mean_resid <= hug_tol
    else:
        generally_above = mean_resid > 0 and frac_on_above >= bias
        generally_below = mean_resid < 0 and frac_on_below >= bias
    around_baseline = hugging_line or abs(frac_above - frac_below) < 0.25
    fit_ok = r_squared >= cfg.min_r_squared
    directional_strength = abs(slope_norm)

    # Channel position 0=lower … 1=upper (chase filter for bullish)
    yhat = float(predicted[-1]) if predicted else price_ref
    band = max(float(residual_std), eps)
    upper_px = yhat + float(cfg.upper_deviation) * band
    lower_px = yhat - float(cfg.lower_deviation) * band
    span = max(upper_px - lower_px, eps)
    channel_position = (price_ref - lower_px) / span
    extended_upper = channel_position >= float(cfg.max_bullish_channel_position)

    # Local / market regime (blocks bullish when major bearish confirmation)
    tail = max(5, n // 4)
    if n >= tail + 1 and source_values[-(tail + 1)] != 0:
        recent_return_bps = (source_values[-1] / source_values[-(tail + 1)] - 1.0) * 10_000
    else:
        recent_return_bps = 0.0
    regime = (market_regime or "").strip().lower() or None
    local_major_bearish = recent_return_bps <= cfg.major_bearish_regime_bps
    structure_bearish = regime in {"downtrend", "bearish", "down"}
    major_bearish_confirmation = bool(
        cfg.block_bullish_on_downtrend_regime and (local_major_bearish or structure_bearish)
    )

    reasons: list[str] = []
    classification = "sideways"

    # Bullish needs real slope + fit + baseline bias — not “around baseline” alone.
    bullish_ok = (
        slope_norm >= cfg.min_slope_norm
        and fit_ok
        and generally_above
        and not major_bearish_confirmation
        and not extended_upper
    )
    bearish_ok = slope_norm <= -cfg.min_slope_norm and fit_ok and generally_below

    # Sideways first: weak normalized slope OR poor directional strength around baseline
    if directional_strength <= cfg.sideways_slope_norm:
        classification = "sideways"
        reasons.append("slope_norm_near_zero")
        if around_baseline or abs(frac_above - 0.5) < 0.1:
            reasons.append("price_fluctuates_around_baseline")
        if not fit_ok:
            reasons.append("insufficient_trend_fit")
    elif bullish_ok:
        classification = "bullish"
        reasons.extend(["positive_normalized_slope", "price_generally_above_baseline", "sufficient_trend_fit"])
    elif bearish_ok:
        classification = "bearish"
        reasons.extend(["negative_normalized_slope", "price_generally_below_baseline", "sufficient_trend_fit"])
    else:
        classification = "sideways"
        reasons.append("failed_directional_criteria")
        if slope_norm > 0 and not generally_above:
            reasons.append("positive_slope_but_not_above_baseline")
        if slope_norm < 0 and not generally_below:
            reasons.append("negative_slope_but_not_below_baseline")
        if not fit_ok:
            reasons.append("insufficient_trend_fit")
        if slope_norm >= cfg.min_slope_norm and major_bearish_confirmation:
            reasons.append("bullish_blocked_by_bearish_regime")
        if slope_norm >= cfg.min_slope_norm and extended_upper:
            reasons.append("bullish_blocked_extended_upper_channel")

    legacy = {"bullish": "up", "bearish": "down", "sideways": "flat"}[classification]
    return {
        "classification": classification,
        "trend": legacy,
        "trend_direction": legacy,
        "slope_raw": slope,
        "slope_normalized": slope_norm,
        "slope_normalized_bps": slope_bps,
        "slope_normalized_atr": slope_atr,
        "normalization": cfg.slope_normalize,
        "normalization_unit": norm_unit,
        "directional_strength": directional_strength,
        "r_squared": r_squared,
        "fit_ok": fit_ok,
        "price_vs_baseline": {
            "fraction_above": frac_above,
            "fraction_below": frac_below,
            "mean_residual": mean_resid,
            "generally_above": generally_above,
            "generally_below": generally_below,
            "around_baseline": around_baseline,
            "channel_position": round(channel_position, 4),
            "extended_upper": extended_upper,
        },
        "atr": atr,
        "recent_return_bps": recent_return_bps,
        "market_regime": regime,
        "local_major_bearish": local_major_bearish,
        "major_bearish_confirmation": major_bearish_confirmation,
        "reasons": reasons,
        "thresholds": {
            "slope_normalize": cfg.slope_normalize,
            "min_slope_norm": cfg.min_slope_norm,
            "sideways_slope_norm": cfg.sideways_slope_norm,
            "min_r_squared": cfg.min_r_squared,
            "baseline_bias_frac": cfg.baseline_bias_frac,
            "major_bearish_regime_bps": cfg.major_bearish_regime_bps,
            "block_bullish_on_downtrend_regime": cfg.block_bullish_on_downtrend_regime,
            "max_bullish_channel_position": cfg.max_bullish_channel_position,
        },
    }


def refine_regression_with_market_regime(reg: dict[str, Any], market_structure: dict[str, Any] | None) -> dict[str, Any]:
    """Re-apply §5.3 classification using market structure regime after stage 6."""
    if not reg.get("ready"):
        return reg
    analysis = reg.get("trend_analysis") or {}
    cfg = RegressionConfig(**{
        k: v
        for k, v in (reg.get("config") or {}).items()
        if k in RegressionConfig.__dataclass_fields__ and k != "timeframes"
    })
    tfs = (reg.get("config") or {}).get("timeframes")
    if tfs:
        cfg.timeframes = tuple(tfs)
    cfg = cfg.normalized()
    pts = ((reg.get("regression_line") or {}).get("points")) or []
    if not pts:
        return reg
    source_values = [float(p.get("source") or p.get("value") or 0) for p in pts]
    predicted = [float(p["value"]) for p in pts]
    # Rebuild minimal candle stubs for ATR if needed — use residual path via stored atr
    candles = [
        {
            "high": s * 1.001,
            "low": s * 0.999,
            "close": s,
            "open": s,
            "ts": p.get("time") or 0,
        }
        for s, p in zip(source_values, pts)
    ]
    regime = None
    if market_structure:
        regime = str(market_structure.get("trend") or market_structure.get("regime") or "") or None
    classified = classify_regression_trend(
        slope=float(reg.get("b1") or reg.get("slope") or 0),
        r_squared=float(reg.get("r_squared") or 0),
        source_values=source_values,
        predicted=predicted,
        candles=candles,
        cfg=cfg,
        market_regime=regime,
        residual_std=float(reg.get("residual_std") or 0),
    )
    out = dict(reg)
    out["trend_analysis"] = classified
    out["classification"] = classified["classification"]
    out["trend"] = classified["trend"]
    out["trend_direction"] = classified["trend_direction"]
    return out


def compute_regression(
    candles: list[dict[str, float]],
    cfg: RegressionConfig,
    *,
    market_regime: str | None = None,
) -> dict[str, Any]:
    """§5.1 trendline + §5.2 channel + §5.3 trend classification."""
    cfg = cfg.normalized()
    need = max(10, min(cfg.lookback, 20))
    base_config = cfg.as_dict()
    if len(candles) < need:
        return {
            "ready": False,
            "reason": "insufficient_candles",
            "section": "5.3_regression_trend_analysis",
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
    # Effective σ for channel width: never collapse to a flat line on near-perfect fits
    atr_win = _atr_value(window, cfg.atr_period)
    last_yhat = predicted[-1] if predicted else 0.0
    resid_std_channel = max(resid_std, atr_win * 0.25, abs(last_yhat) * 0.0005)
    upper_series = [yhat + up_w * resid_std_channel for yhat in predicted]
    lower_series = [yhat - lo_w * resid_std_channel for yhat in predicted]

    y0, y1 = predicted[0], predicted[-1]
    upper0, upper1 = upper_series[0], upper_series[-1]
    lower0, lower1 = lower_series[0], lower_series[-1]

    last_price = float(window[-1]["close"])
    last_source = ys[-1]
    yhat_last = predicted[-1]
    distance = last_source - yhat_last
    distance_pct = (distance / yhat_last * 100.0) if yhat_last else 0.0
    distance_bps = distance_pct * 100.0

    if last_source >= yhat_last:
        half = (up_w * resid_std) or 1e-12
        pos = (last_source - yhat_last) / half
    else:
        half = (lo_w * resid_std) or 1e-12
        pos = (last_source - yhat_last) / half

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

    classified = classify_regression_trend(
        slope=b1,
        r_squared=r_squared,
        source_values=ys,
        predicted=predicted,
        candles=window,
        cfg=cfg,
        market_regime=market_regime,
        residual_std=resid_std,
    )
    trend = classified["trend"]

    channel_block = {
        "enabled": cfg.channel_enabled,
        "upper_deviation": up_w,
        "lower_deviation": lo_w,
        "residual_std": resid_std,
        "residual_std_channel": resid_std_channel,
        "upper_start": upper0,
        "upper_end": upper1,
        "lower_start": lower0,
        "lower_end": lower1,
        "middle_start": y0,
        "middle_end": y1,
        "std": resid_std,
        "std_mult": cfg.channel_std,
        "points": {
            "upper": upper_points,
            "middle": middle_points,
            "lower": lower_points,
        },
    }

    return {
        "ready": True,
        "section": "5.3_regression_trend_analysis",
        "sections": [
            "5.1_linear_regression_trendline",
            "5.2_regression_channel",
            "5.3_regression_trend_analysis",
        ],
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
        "regression_line": {"start": y0, "end": y1, "points": middle_points},
        "regression_channel": channel_block,
        "trend_analysis": classified,
        "classification": classified["classification"],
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
        "slope_bps_per_bar": classified["slope_normalized_bps"],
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

    return {
        "ready": True,
        "section": reg.get("section"),
        "sections": reg.get("sections"),
        "trend": reg.get("trend"),
        "classification": reg.get("classification"),
        "trend_analysis": reg.get("trend_analysis"),
        "slope_bps_per_bar": reg.get("slope_bps_per_bar"),
        "metrics": {
            "b0": reg.get("b0"),
            "b1": reg.get("b1"),
            "r_squared": reg.get("r_squared"),
            "residual_std": reg.get("residual_std"),
            "upper_deviation": cfg.upper_deviation,
            "lower_deviation": cfg.lower_deviation,
            "classification": reg.get("classification"),
            "slope_normalized": (reg.get("trend_analysis") or {}).get("slope_normalized"),
            "distance_to_regression": reg.get("distance_to_regression"),
            "formula": reg.get("formula"),
            "lookback": reg.get("lookback"),
            "source": cfg.source,
        },
        "visibility": reg.get("visibility"),
        "auto_drawing": reg.get("auto_drawing"),
        "lines": {
            "regression": _line(middle) if show_line else [],
            "middle": _line(middle) if show_line else [],
            "channel_upper": _line(upper) if show_channel else [],
            "channel_lower": _line(lower) if show_channel else [],
        },
        "raw": reg,
    }
