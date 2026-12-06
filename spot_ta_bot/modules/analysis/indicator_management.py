"""PRD §6 — Technical Indicator Engine management.

Per-indicator enable/disable, parameters, timeframe, source, signal conditions,
weights, live values, historical signals, and performance comparison.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.analysis.indicators import (
    INDICATOR_SOURCES,
    IndicatorConfig,
    compute_indicators,
)

DEFAULT_INDICATOR_TIMEFRAMES = ("5m", "15m", "1h")

# Catalog of managed indicators (admin UI + engine) — PRD §6.1
INDICATOR_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "ema",
        "name": "EMA (9/20/50/200)",
        "family": "trend",
        "required": True,
        "value_keys": ("ema_9", "ema_20", "ema_50", "ema_200", "ema_trend"),
        "param_keys": ("ema_fast", "ema_slow", "ema_50", "ema_200"),
        "default_params": {"ema_fast": 9, "ema_slow": 20, "ema_50": 50, "ema_200": 200},
        "default_signal": {
            "buy": {"rule": "ema_crossover_bullish"},
            "sell": {"rule": "ema_crossover_bearish"},
        },
        "default_weight": 0.9,
        "uses": ["trend_direction", "pullback_confirmation", "moving_average_crossover", "dynamic_support_resistance"],
        "score_family": "trend",
        "note": "Buy/sell vote only on true EMA9/20 cross event; alignment is context",
    },
    {
        "id": "rsi",
        "name": "RSI",
        "family": "momentum",
        "required": True,
        "value_keys": ("rsi", "rsi_divergence"),
        "param_keys": ("rsi_period", "rsi_buy_below", "rsi_sell_above"),
        "default_params": {"rsi_period": 14, "rsi_buy_below": 30.0, "rsi_sell_above": 70.0},
        "default_signal": {
            "buy": {"rule": "rsi_bullish_recovery"},
            "sell": {"rule": "rsi_gte", "threshold_key": "rsi_sell_above"},
        },
        "default_weight": 0.7,
        "uses": ["momentum_confirmation", "bullish_recovery", "bearish_weakening", "divergence_detection"],
        "note": "Raw RSI≤30 is context only — never a standalone buy",
    },
    {
        "id": "macd",
        "name": "MACD",
        "family": "momentum",
        "required": True,
        "value_keys": ("macd", "macd_signal", "macd_hist", "macd_hist_strength"),
        "param_keys": ("macd_fast", "macd_slow", "macd_signal"),
        "default_params": {"macd_fast": 12, "macd_slow": 26, "macd_signal": 9},
        "default_signal": {
            "buy": {"rule": "macd_hist_cross_up"},
            "sell": {"rule": "macd_hist_cross_down"},
        },
        "default_weight": 0.85,
        "uses": ["momentum_crossover", "histogram_strength", "trend_confirmation"],
        "score_family": "trend",
        "note": "Vote on histogram flip; correlated with EMA — anti-redundancy applies",
    },
    {
        "id": "bollinger",
        "name": "Bollinger Bands",
        "family": "volatility",
        "required": True,
        "value_keys": ("bb_mid", "bb_upper", "bb_lower", "bb_width"),
        "param_keys": ("bb_period", "bb_std"),
        "default_params": {"bb_period": 20, "bb_std": 2.0},
        "default_signal": {
            "buy": {"rule": "close_lte_bb_lower_sideways"},
            "sell": {"rule": "close_gte_bb_upper"},
        },
        "default_weight": 0.5,
        "uses": ["volatility_analysis", "band_breakout", "mean_reversion", "price_extension"],
        "note": "Mean-reversion buys only in sideways ADX — avoid fighting trends",
    },
    {
        "id": "atr",
        "name": "ATR",
        "family": "volatility",
        "required": True,
        "value_keys": ("atr", "atr_stop_distance"),
        "param_keys": ("atr_period",),
        "default_params": {"atr_period": 14},
        "default_signal": {"buy": {"rule": "none"}, "sell": {"rule": "none"}},
        "default_weight": 0.5,
        "uses": ["stop_loss_distance", "volatility_filter", "position_risk_calculation", "dynamic_trailing_stop"],
        "note": "Risk/volatility context — not a direct buy/sell vote",
    },
    {
        "id": "adx",
        "name": "ADX",
        "family": "trend_strength",
        "required": True,
        "value_keys": ("adx", "plus_di", "minus_di", "adx_regime"),
        "param_keys": ("adx_period", "adx_trend_threshold"),
        "default_params": {"adx_period": 14, "adx_trend_threshold": 25.0},
        "default_signal": {
            "buy": {"rule": "adx_trending_plus_di"},
            "sell": {"rule": "adx_trending_minus_di"},
        },
        "default_weight": 1.0,
        "uses": ["trend_strength", "trend_vs_sideways_classification"],
        "note": "Threshold 25 reduces chop false trends vs classic 20",
    },
    {
        "id": "volume",
        "name": "Volume Analysis",
        "family": "volume",
        "required": True,
        "value_keys": ("volume", "volume_ma", "volume_ratio", "volume_breakout", "volume_unusual"),
        "param_keys": ("volume_ma", "volume_breakout_ratio", "volume_unusual_ratio"),
        "default_params": {"volume_ma": 20, "volume_breakout_ratio": 1.5, "volume_unusual_ratio": 2.5},
        "default_signal": {
            "buy": {"rule": "volume_breakout"},
            "sell": {"rule": "volume_breakout"},
        },
        "default_weight": 1.0,
        "uses": ["current_volume", "average_volume_20", "volume_ratio", "volume_breakout", "unusual_volume"],
        "note": "Primary VBR filter — breakout requires ≥1.5× MA20",
    },
    {
        "id": "vwap",
        "name": "VWAP",
        "family": "intraday",
        "required": True,
        "value_keys": ("vwap", "price_vs_vwap"),
        "param_keys": (),
        "default_params": {},
        "default_signal": {
            "buy": {"rule": "price_above_vwap_trend_confirm"},
            "sell": {"rule": "price_below_vwap_trend_confirm"},
        },
        "default_weight": 0.6,
        "uses": ["price_vs_vwap", "intraday_trend_confirmation", "pullback_confirmation"],
        "note": "Session VWAP confirm only with ADX trend — not a standalone buy",
    },
    # Optional modules (§6.1) — default disabled
    {
        "id": "stoch_rsi",
        "name": "Stochastic RSI",
        "family": "momentum",
        "required": False,
        "optional": True,
        "value_keys": ("stoch_rsi_k", "stoch_rsi_d"),
        "param_keys": ("stoch_rsi_period", "stoch_rsi_k", "stoch_rsi_d"),
        "default_params": {"stoch_rsi_period": 14, "stoch_rsi_k": 3, "stoch_rsi_d": 3},
        "default_signal": {"buy": {"rule": "stoch_rsi_oversold"}, "sell": {"rule": "stoch_rsi_overbought"}},
        "default_weight": 0.6,
        "default_enabled": False,
    },
    {
        "id": "supertrend",
        "name": "Supertrend",
        "family": "trend",
        "required": False,
        "optional": True,
        "value_keys": ("supertrend", "supertrend_direction"),
        "param_keys": ("supertrend_atr_mult", "atr_period"),
        "default_params": {"supertrend_atr_mult": 3.0, "atr_period": 14},
        "default_signal": {"buy": {"rule": "supertrend_bullish"}, "sell": {"rule": "supertrend_bearish"}},
        "default_weight": 0.7,
        "default_enabled": False,
        "score_family": "trend",
        "note": "Optional; overlaps EMA/MACD — anti-redundancy applies when enabled",
    },
    {
        "id": "obv",
        "name": "OBV",
        "family": "volume",
        "required": False,
        "optional": True,
        "value_keys": ("obv",),
        "param_keys": (),
        "default_params": {},
        "default_signal": {"buy": {"rule": "none"}, "sell": {"rule": "none"}},
        "default_weight": 0.4,
        "default_enabled": False,
    },
    {
        "id": "pivots",
        "name": "Pivot Points",
        "family": "levels",
        "required": False,
        "optional": True,
        "value_keys": ("pivots",),
        "param_keys": (),
        "default_params": {},
        "default_signal": {"buy": {"rule": "none"}, "sell": {"rule": "none"}},
        "default_weight": 0.4,
        "default_enabled": False,
    },
    {
        "id": "support_resistance",
        "name": "Support & Resistance",
        "family": "levels",
        "required": False,
        "optional": True,
        "value_keys": ("support", "resistance"),
        "param_keys": ("sr_lookback",),
        "default_params": {"sr_lookback": 20},
        "default_signal": {"buy": {"rule": "none"}, "sell": {"rule": "none"}},
        "default_weight": 0.7,
        "default_enabled": True,
        "note": "Enabled for VBR break+retest level quality",
    },
)


def _settings_path() -> Path:
    raw = (
        os.getenv("INDICATOR_SETTINGS_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base / "indicator_settings.json"


def _history_path() -> Path:
    raw = (
        os.getenv("INDICATOR_HISTORY_PATH")
        or os.getenv("INDICATOR_SETTINGS_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base / "indicator_history.json"


def default_indicator_entries() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for item in INDICATOR_CATALOG:
        enabled = bool(item.get("default_enabled", True if item.get("required", True) else False))
        if item.get("optional"):
            enabled = bool(item.get("default_enabled", False))
        out[item["id"]] = {
            "id": item["id"],
            "name": item["name"],
            "enabled": enabled,
            "timeframe": "5m",
            "source": "close",
            "params": dict(item["default_params"]),
            "signal_conditions": deepcopy(item["default_signal"]),
            "weight": float(item["default_weight"]),
            "family": item["family"],
            "required": bool(item.get("required", False)),
            "optional": bool(item.get("optional", False)),
            "uses": list(item.get("uses") or []),
            "score_family": item.get("score_family"),
        }
    return out


def _merge_entries(raw: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    base = default_indicator_entries()
    if not raw:
        return base
    items = raw.get("indicators") if isinstance(raw, dict) and "indicators" in raw else raw
    if not isinstance(items, dict):
        return base
    for iid, entry in items.items():
        if iid not in base or not isinstance(entry, dict):
            continue
        cur = base[iid]
        if "enabled" in entry:
            cur["enabled"] = bool(entry["enabled"])
        if "timeframe" in entry and entry["timeframe"]:
            cur["timeframe"] = str(entry["timeframe"])
        if "source" in entry and str(entry["source"]).lower() in INDICATOR_SOURCES:
            cur["source"] = str(entry["source"]).lower()
        if isinstance(entry.get("params"), dict):
            cur["params"].update(entry["params"])
        if isinstance(entry.get("signal_conditions"), dict):
            cur["signal_conditions"] = {**cur["signal_conditions"], **entry["signal_conditions"]}
        if entry.get("weight") is not None:
            cur["weight"] = max(0.0, float(entry["weight"]))
    return base


def entries_to_config(entries: dict[str, dict[str, Any]], base: IndicatorConfig | None = None) -> IndicatorConfig:
    cfg = base or IndicatorConfig()
    params: dict[str, Any] = {}
    for entry in entries.values():
        params.update(entry.get("params") or {})
    enabled = {iid: bool(e.get("enabled", True)) for iid, e in entries.items()}
    weights = {iid: float(e.get("weight", 1.0)) for iid, e in entries.items()}
    # Prefer EMA/RSI sources; fall back to first enabled / close
    src = "close"
    for preferred in ("ema", "rsi", "macd", "bollinger"):
        if preferred in entries and entries[preferred].get("source"):
            src = str(entries[preferred]["source"])
            break
    active_tf = str((entries.get("ema") or entries.get("rsi") or {}).get("timeframe") or cfg.active_timeframe or "15m")
    return IndicatorConfig(
        ema_fast=int(params.get("ema_fast", cfg.ema_fast)),
        ema_slow=int(params.get("ema_slow", cfg.ema_slow)),
        ema_50=int(params.get("ema_50", cfg.ema_50)),
        ema_200=int(params.get("ema_200", cfg.ema_200)),
        rsi_period=int(params.get("rsi_period", cfg.rsi_period)),
        rsi_buy_below=float(params.get("rsi_buy_below", cfg.rsi_buy_below)),
        rsi_sell_above=float(params.get("rsi_sell_above", cfg.rsi_sell_above)),
        macd_fast=int(params.get("macd_fast", cfg.macd_fast)),
        macd_slow=int(params.get("macd_slow", cfg.macd_slow)),
        macd_signal=int(params.get("macd_signal", cfg.macd_signal)),
        bb_period=int(params.get("bb_period", cfg.bb_period)),
        bb_std=float(params.get("bb_std", cfg.bb_std)),
        atr_period=int(params.get("atr_period", cfg.atr_period)),
        volume_ma=int(params.get("volume_ma", cfg.volume_ma)),
        volume_breakout_ratio=float(params.get("volume_breakout_ratio", cfg.volume_breakout_ratio)),
        volume_unusual_ratio=float(params.get("volume_unusual_ratio", cfg.volume_unusual_ratio)),
        adx_period=int(params.get("adx_period", cfg.adx_period)),
        adx_trend_threshold=float(params.get("adx_trend_threshold", cfg.adx_trend_threshold)),
        supertrend_atr_mult=float(params.get("supertrend_atr_mult", cfg.supertrend_atr_mult)),
        stoch_rsi_period=int(params.get("stoch_rsi_period", cfg.stoch_rsi_period)),
        stoch_rsi_k=int(params.get("stoch_rsi_k", cfg.stoch_rsi_k)),
        stoch_rsi_d=int(params.get("stoch_rsi_d", cfg.stoch_rsi_d)),
        sr_lookback=int(params.get("sr_lookback", cfg.sr_lookback)),
        source=src if src in INDICATOR_SOURCES else "close",
        active_timeframe=active_tf,
        timeframes=tuple(cfg.timeframes) if cfg.timeframes else DEFAULT_INDICATOR_TIMEFRAMES,
        enabled=enabled,
        weights=weights,
        indicators=entries,
        anti_redundancy=bool(getattr(cfg, "anti_redundancy", True)),
    ).normalized()


def apply_professional_indicator_upgrade(cfg: IndicatorConfig, *, force: bool = False) -> IndicatorConfig:
    """One-shot professional defaults that cut false persistent-state signals.

    Safe to call on boot: skips if settings already carry professional_upgrade_v1
    unless force=True. Does not erase admin custom EMA/RSI periods.
    """
    import os

    enabled = (os.getenv("IND_PROFESSIONAL_UPGRADE") or "1").strip().lower() in {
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
    if not c.indicators:
        c.indicators = default_indicator_entries()
    had_prior_settings = bool(raw.get("indicators") or raw.get("weights") or raw.get("rsi_period"))
    # Harden thresholds without wiping custom periods / admin weights
    c.adx_trend_threshold = max(float(c.adx_trend_threshold or 0), 25.0)
    c.volume_breakout_ratio = max(float(c.volume_breakout_ratio or 0), 1.5)
    c.volume_unusual_ratio = max(float(c.volume_unusual_ratio or 0), 2.5)
    c.vwap_session_reset = True
    c.anti_redundancy = True
    c.trend_family_secondary_weight_scale = min(
        float(c.trend_family_secondary_weight_scale or 0.25), 0.25
    )

    weight_targets = {
        "ema": 0.9,
        "rsi": 0.7,
        "macd": 0.85,
        "bollinger": 0.5,
        "atr": 0.5,
        "adx": 1.0,
        "volume": 1.0,
        "vwap": 0.6,
        "support_resistance": 0.7,
    }
    # Apply professional weights only on fresh installs (or force) — respect admin weights.
    if force or not had_prior_settings:
        for iid, w in weight_targets.items():
            c.weights[iid] = float(w)
            if iid in c.indicators:
                c.indicators[iid]["weight"] = float(w)
    # Enable S/R for VBR; keep noisy optionals off on first upgrade only
    if "support_resistance" in c.indicators:
        c.indicators["support_resistance"]["enabled"] = True
        c.enabled["support_resistance"] = True
    if force or not had_prior_settings:
        for noisy in ("stoch_rsi", "supertrend", "obv", "pivots"):
            if noisy in c.indicators:
                c.indicators[noisy]["enabled"] = False
                c.enabled[noisy] = False
    if "adx" in c.indicators:
        c.indicators["adx"].setdefault("params", {})["adx_trend_threshold"] = c.adx_trend_threshold
    if "volume" in c.indicators:
        c.indicators["volume"].setdefault("params", {})["volume_breakout_ratio"] = c.volume_breakout_ratio
        c.indicators["volume"].setdefault("params", {})["volume_unusual_ratio"] = c.volume_unusual_ratio

    # Refresh signal rules from catalog (event-based) once
    defaults = default_indicator_entries()
    for iid, entry in c.indicators.items():
        if iid in defaults:
            entry["signal_conditions"] = deepcopy(defaults[iid]["signal_conditions"])

    saved = save_indicator_settings(c)
    # Stamp upgrade marker
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            payload["professional_upgrade_v1"] = True
            payload["professional_upgrade_note"] = (
                "Eventized EMA/MACD; ADX≥25; volume≥1.5x; session VWAP; S/R on; optionals off"
            )
            path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        pass
    return saved


def load_indicator_settings(base: IndicatorConfig | None = None) -> IndicatorConfig:
    cfg = (base or IndicatorConfig()).normalized()
    path = _settings_path()
    if not path.is_file():
        # Ensure entries exist even without file
        if not cfg.indicators:
            cfg.indicators = default_indicator_entries()
            cfg.enabled = {k: bool(v.get("enabled", True)) for k, v in cfg.indicators.items()}
            cfg.weights = {k: float(v.get("weight", 1.0)) for k, v in cfg.indicators.items()}
        return apply_professional_indicator_upgrade(cfg)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return apply_professional_indicator_upgrade(cfg)
    entries = _merge_entries(raw)
    # Flat param overrides (legacy admin save)
    flat_keys = (
        "ema_fast",
        "ema_slow",
        "ema_50",
        "ema_200",
        "rsi_period",
        "rsi_buy_below",
        "rsi_sell_above",
        "macd_fast",
        "macd_slow",
        "macd_signal",
        "bb_period",
        "bb_std",
        "atr_period",
        "volume_ma",
        "volume_breakout_ratio",
        "volume_unusual_ratio",
        "adx_period",
        "adx_trend_threshold",
        "supertrend_atr_mult",
        "stoch_rsi_period",
        "stoch_rsi_k",
        "stoch_rsi_d",
        "sr_lookback",
        "source",
        "active_timeframe",
    )
    for k in flat_keys:
        if k in raw and raw[k] is not None:
            if k == "source" and str(raw[k]).lower() in INDICATOR_SOURCES:
                for e in entries.values():
                    e["source"] = str(raw[k]).lower()
            elif k == "active_timeframe":
                for e in entries.values():
                    e["timeframe"] = str(raw[k])
            else:
                for e in entries.values():
                    if k in (e.get("params") or {}):
                        e["params"][k] = raw[k]
    merged = entries_to_config(entries, cfg)
    if raw.get("timeframes"):
        tfs = raw["timeframes"]
        if isinstance(tfs, str):
            tfs = [t.strip() for t in tfs.split(",") if t.strip()]
        merged.timeframes = tuple(tfs) or DEFAULT_INDICATOR_TIMEFRAMES
    if raw.get("source") and str(raw["source"]).lower() in INDICATOR_SOURCES:
        merged.source = str(raw["source"]).lower()
    if raw.get("active_timeframe"):
        merged.active_timeframe = str(raw["active_timeframe"])
    return apply_professional_indicator_upgrade(merged.normalized())


def save_indicator_settings(cfg: IndicatorConfig) -> IndicatorConfig:
    c = cfg.normalized()
    if not c.indicators:
        c.indicators = default_indicator_entries()
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = c.as_dict()
    payload["updated_at"] = time.time()
    # Preserve professional upgrade marker across admin saves
    if path.is_file():
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(old, dict) and old.get("professional_upgrade_v1"):
                payload["professional_upgrade_v1"] = True
                if old.get("professional_upgrade_note"):
                    payload["professional_upgrade_note"] = old["professional_upgrade_note"]
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
    path.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    return c


def apply_indicator_settings_to_bot(cfg: IndicatorConfig) -> None:
    """Hot-apply; mutate nested IndicatorConfig (SystemConfig may be frozen)."""
    try:
        from spot_ta_bot.runtime_registry import get_bot
    except Exception:  # noqa: BLE001
        return
    bot = get_bot()
    if bot is None:
        return
    c = cfg.normalized()
    target = getattr(getattr(bot, "cfg", None), "indicator", None)
    if target is None:
        return
    for key, val in c.as_dict().items():
        if key == "method":
            continue
        if key == "timeframes":
            setattr(target, key, tuple(val))
        elif hasattr(target, key):
            setattr(target, key, val)
    if hasattr(bot, "backend") and hasattr(bot.backend, "indicators"):
        bot.backend.indicators.config = target
    if hasattr(bot, "backend") and hasattr(bot.backend, "signal_scoring"):
        eng = getattr(bot.backend.signal_scoring, "_engine", None)
        if eng is not None and hasattr(eng, "indicator_cfg"):
            eng.indicator_cfg = target
    if hasattr(bot, "analysis") and hasattr(bot.analysis, "indicator_cfg"):
        bot.analysis.indicator_cfg = target


def load_indicator_history(*, limit: int = 500) -> dict[str, Any]:
    path = _history_path()
    if not path.is_file():
        return {"ok": True, "signals": [], "updated_at": None}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {"ok": True, "signals": [], "updated_at": None}
    signals = list(raw.get("signals") or [])
    if limit and len(signals) > limit:
        signals = signals[-limit:]
    return {"ok": True, "signals": signals, "updated_at": raw.get("updated_at"), "path": str(path)}


def _save_history(signals: list[dict[str, Any]]) -> None:
    path = _history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if len(signals) > 5000:
        signals = signals[-5000:]
    payload = {"signals": signals, "updated_at": time.time()}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def detect_indicator_signals(
    *,
    values: dict[str, Any],
    cfg: IndicatorConfig,
    candle_close_ts: int | None = None,
) -> list[dict[str, Any]]:
    """Evaluate per-indicator signal conditions on the latest closed values."""
    entries = cfg.indicators or default_indicator_entries()
    out: list[dict[str, Any]] = []
    close = values.get("close")
    ts = int(candle_close_ts or 0)

    def _add(iid: str, kind: str, code: str, detail: str) -> None:
        if not cfg.is_enabled(iid):
            return
        entry = entries.get(iid) or {}
        out.append(
            {
                "indicator_id": iid,
                "name": entry.get("name") or iid,
                "kind": kind,  # buy | sell | context
                "code": code,
                "detail": detail,
                "weight": float(entry.get("weight") or cfg.weights.get(iid) or 1.0),
                "score_family": entry.get("score_family")
                or next((c.get("score_family") for c in INDICATOR_CATALOG if c["id"] == iid), None),
                "value": {
                    k: values.get(k)
                    for k in (next((c["value_keys"] for c in INDICATOR_CATALOG if c["id"] == iid), ()))
                },
                "candle_close_ts": ts,
                "spot_only": True,
                "section": "6.1_required_indicators",
            }
        )

    # EMA — true cross = buy/sell; persistent alignment = context only
    ema_f, ema_s = values.get("ema_9", values.get("ema_fast")), values.get("ema_20", values.get("ema_slow"))
    if values.get("ema_crossover_bullish"):
        _add("ema", "buy", "ema_crossover_bullish", f"EMA9 crossed above EMA20 ({ema_f}>{ema_s})")
    elif values.get("ema_crossover_bearish"):
        _add("ema", "sell", "ema_crossover_bearish", f"EMA9 crossed below EMA20 ({ema_f}<{ema_s})")
    elif values.get("ema_aligned_bullish") or (ema_f is not None and ema_s is not None and ema_f > ema_s):
        _add("ema", "context", "ema_aligned_bullish", f"EMA9>EMA20 aligned ({ema_f:.4f}>{ema_s:.4f})")
    elif values.get("ema_aligned_bearish") or (ema_f is not None and ema_s is not None and ema_f < ema_s):
        _add("ema", "context", "ema_aligned_bearish", f"EMA9<EMA20 aligned ({ema_f:.4f}<{ema_s:.4f})")
    if values.get("ema_pullback_near_20") and values.get("ema_trend") == "bullish":
        _add("ema", "buy", "ema_pullback_support", "pullback near EMA20 in bullish stack")

    # RSI — oversold is context (never a buy alone); overbought can warn sell
    rsi = values.get("rsi")
    if rsi is not None:
        if rsi <= cfg.rsi_buy_below:
            _add("rsi", "context", "rsi_oversold_context_only", f"RSI {rsi:.2f} <= {cfg.rsi_buy_below}")
        elif rsi >= cfg.rsi_sell_above:
            _add("rsi", "sell", "rsi_overbought", f"RSI {rsi:.2f} >= {cfg.rsi_sell_above}")
        elif 30 < float(rsi) <= 55 and float(values.get("macd_hist") or 0) >= 0:
            _add("rsi", "buy", "rsi_bullish_recovery", f"RSI recovery {rsi:.2f} with MACD≥0")
    if values.get("rsi_divergence") == "bullish":
        _add("rsi", "buy", "rsi_bullish_divergence", "bullish RSI divergence")
    elif values.get("rsi_divergence") == "bearish":
        _add("rsi", "sell", "rsi_bearish_divergence", "bearish RSI divergence")

    # MACD — flip events are buy/sell; sign alone is context
    hist = values.get("macd_hist")
    if values.get("macd_hist_cross_up"):
        _add("macd", "buy", "macd_hist_cross_up", f"MACD hist flipped + ({hist})")
    elif values.get("macd_hist_cross_down"):
        _add("macd", "sell", "macd_hist_cross_down", f"MACD hist flipped − ({hist})")
    elif hist is not None:
        if hist > 0:
            _add("macd", "context", "macd_hist_pos", f"MACD hist {hist:.6f} > 0")
        elif hist < 0:
            _add("macd", "context", "macd_hist_neg", f"MACD hist {hist:.6f} < 0")

    # Bollinger — lower-band buy only in sideways regime
    bb_u, bb_l = values.get("bb_upper"), values.get("bb_lower")
    regime = values.get("adx_regime")
    if close is not None and bb_l is not None and close <= bb_l:
        if regime == "sideways":
            _add("bollinger", "buy", "close_lte_bb_lower_sideways", f"close {close:.4f} <= lower {bb_l:.4f} (sideways)")
        else:
            _add("bollinger", "context", "close_lte_bb_lower", f"close at lower band (trend={regime})")
    if close is not None and bb_u is not None and close >= bb_u:
        _add("bollinger", "sell", "close_gte_bb_upper", f"close {close:.4f} >= upper {bb_u:.4f}")

    # Volume analysis
    if values.get("volume_breakout"):
        _add("volume", "context", "volume_breakout", f"vol ratio {values.get('volume_ratio')}")
    if values.get("volume_unusual"):
        _add("volume", "context", "unusual_volume", f"vol ratio {values.get('volume_ratio')}")

    # ATR context
    atr = values.get("atr")
    if atr is not None and cfg.is_enabled("atr"):
        _add("atr", "context", "atr_stop_distance", f"ATR {atr:.6f} (stop/risk distance)")

    # ADX regime
    adx = values.get("adx")
    if adx is not None and cfg.is_enabled("adx"):
        regime = values.get("adx_regime")
        _add("adx", "context", f"adx_{regime or 'level'}", f"ADX {adx:.2f} thr={cfg.adx_trend_threshold}")
        if regime == "trending":
            if (values.get("plus_di") or 0) > (values.get("minus_di") or 0):
                _add("adx", "buy", "adx_trending_plus_di", "ADX trending +DI > -DI")
            elif (values.get("minus_di") or 0) > (values.get("plus_di") or 0):
                _add("adx", "sell", "adx_trending_minus_di", "ADX trending -DI > +DI")

    # VWAP — trend confirmation only (not a standalone buy in chop)
    plus_di = float(values.get("plus_di") or 0)
    minus_di = float(values.get("minus_di") or 0)
    if values.get("price_vs_vwap") == "above":
        if regime == "trending" and plus_di > minus_di:
            _add("vwap", "buy", "price_above_vwap_trend_confirm", f"above session VWAP + ADX trend {values.get('vwap')}")
        else:
            _add("vwap", "context", "price_above_vwap", f"price above VWAP {values.get('vwap')}")
    elif values.get("price_vs_vwap") == "below":
        if regime == "trending" and minus_di > plus_di:
            _add("vwap", "sell", "price_below_vwap_trend_confirm", f"below session VWAP + ADX trend {values.get('vwap')}")
        else:
            _add("vwap", "context", "price_below_vwap", f"price below VWAP {values.get('vwap')}")

    # Optional Supertrend
    if values.get("supertrend_direction") == 1:
        _add("supertrend", "buy", "supertrend_bullish", f"ST {values.get('supertrend')}")
    elif values.get("supertrend_direction") == -1:
        _add("supertrend", "sell", "supertrend_bearish", f"ST {values.get('supertrend')}")

    # Optional Stochastic RSI
    sk = values.get("stoch_rsi_k")
    if sk is not None:
        if sk <= 20:
            _add("stoch_rsi", "buy", "stoch_rsi_oversold", f"%K {sk:.2f}")
        elif sk >= 80:
            _add("stoch_rsi", "sell", "stoch_rsi_overbought", f"%K {sk:.2f}")

    return out


def commit_indicator_signals(
    *,
    symbol: str,
    interval: str,
    candle_close_ts: int,
    signals: list[dict[str, Any]],
) -> dict[str, Any]:
    """Append new indicator signals without rewriting prior rows for same key."""
    if not signals:
        return {"ok": True, "added": 0, "skipped_existing": 0}
    hist = load_indicator_history(limit=5000)
    existing = {
        f"{s.get('symbol')}|{s.get('interval')}|{s.get('candle_close_ts')}|{s.get('indicator_id')}|{s.get('code')}"
        for s in hist["signals"]
    }
    added = 0
    skipped = 0
    ts = int(candle_close_ts)
    for sig in signals:
        key = f"{symbol}|{interval}|{ts}|{sig.get('indicator_id')}|{sig.get('code')}"
        if key in existing:
            skipped += 1
            continue
        row = {
            "snapshot_id": str(uuid.uuid4()),
            "key": key,
            "symbol": symbol,
            "interval": interval,
            "candle_close_ts": ts,
            "confirmed": True,
            "repaint_protected": True,
            **sig,
            "created_at": time.time(),
            "section": "6_technical_indicator_engine",
        }
        hist["signals"].append(row)
        existing.add(key)
        added += 1
    _save_history(hist["signals"])
    return {"ok": True, "added": added, "skipped_existing": skipped}


def compare_indicator_performance(
    *,
    symbol: str | None = None,
    interval: str | None = None,
    lookback_signals: int = 200,
) -> dict[str, Any]:
    """Compare historical indicator signal counts / buy-sell balance for review."""
    hist = load_indicator_history(limit=lookback_signals * 3)
    rows = list(hist.get("signals") or [])
    if symbol:
        rows = [r for r in rows if r.get("symbol") == symbol]
    if interval:
        rows = [r for r in rows if r.get("interval") == interval]
    rows = rows[-lookback_signals:]
    by_id: dict[str, dict[str, Any]] = {}
    for item in INDICATOR_CATALOG:
        by_id[item["id"]] = {
            "indicator_id": item["id"],
            "name": item["name"],
            "family": item["family"],
            "total_signals": 0,
            "buy_signals": 0,
            "sell_signals": 0,
            "context_signals": 0,
            "weighted_score": 0.0,
            "last_signal_ts": None,
            "last_code": None,
        }
    for r in rows:
        iid = r.get("indicator_id") or ""
        if iid not in by_id:
            by_id[iid] = {
                "indicator_id": iid,
                "name": r.get("name") or iid,
                "family": "custom",
                "total_signals": 0,
                "buy_signals": 0,
                "sell_signals": 0,
                "context_signals": 0,
                "weighted_score": 0.0,
                "last_signal_ts": None,
                "last_code": None,
            }
        row = by_id[iid]
        row["total_signals"] += 1
        kind = r.get("kind")
        w = float(r.get("weight") or 1.0)
        if kind == "buy":
            row["buy_signals"] += 1
            row["weighted_score"] += w
        elif kind == "sell":
            row["sell_signals"] += 1
            row["weighted_score"] -= w
        else:
            row["context_signals"] += 1
        row["last_signal_ts"] = r.get("candle_close_ts")
        row["last_code"] = r.get("code")

    ranked = sorted(by_id.values(), key=lambda x: (x["total_signals"], abs(x["weighted_score"])), reverse=True)
    return {
        "ok": True,
        "section": "6_technical_indicator_engine",
        "symbol": symbol,
        "interval": interval,
        "sample_size": len(rows),
        "comparison": ranked,
        "note": "Comparison uses historical signal frequency and weighted buy/sell balance (review aid, not expectancy).",
    }


def build_management_payload(
    *,
    cfg: IndicatorConfig,
    live_values: dict[str, Any] | None = None,
    computed: dict[str, Any] | None = None,
    symbol: str | None = None,
    interval: str | None = None,
) -> dict[str, Any]:
    entries = cfg.indicators or default_indicator_entries()
    values = live_values or (computed or {}).get("values") or {}
    cards = []
    for meta in INDICATOR_CATALOG:
        iid = meta["id"]
        entry = entries.get(iid) or default_indicator_entries()[iid]
        vals = {k: values.get(k) for k in meta["value_keys"]}
        cards.append(
            {
                **entry,
                "catalog": {
                    "family": meta["family"],
                    "required": bool(meta.get("required", False)),
                    "optional": bool(meta.get("optional", False)),
                    "value_keys": list(meta["value_keys"]),
                    "param_keys": list(meta["param_keys"]),
                    "note": meta.get("note"),
                },
                "current_values": vals,
                "ready": all(v is not None for v in vals.values()) if vals else False,
            }
        )
    hist = load_indicator_history(limit=50)
    sym_hist = [
        s
        for s in hist.get("signals") or []
        if (symbol is None or s.get("symbol") == symbol) and (interval is None or s.get("interval") == interval)
    ]
    return {
        "section": "6_technical_indicator_engine",
        "auto_calculated": True,
        "catalog": list(INDICATOR_CATALOG),
        "indicators": cards,
        "config": cfg.as_dict(),
        "live_values": values,
        "computed_ready": bool((computed or {}).get("ready")),
        "history_preview": sym_hist[-20:],
        "history_count": len(sym_hist),
        "admin_capabilities": [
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
    }
