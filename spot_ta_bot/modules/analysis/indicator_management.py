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

# Catalog of managed indicators (admin UI + engine)
INDICATOR_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "id": "ema",
        "name": "EMA Cross",
        "family": "trend",
        "value_keys": ("ema_fast", "ema_slow"),
        "param_keys": ("ema_fast", "ema_slow"),
        "default_params": {"ema_fast": 9, "ema_slow": 21},
        "default_signal": {
            "buy": {"rule": "ema_fast_above_slow"},
            "sell": {"rule": "ema_fast_below_slow"},
        },
        "default_weight": 1.0,
    },
    {
        "id": "rsi",
        "name": "RSI",
        "family": "momentum",
        "value_keys": ("rsi",),
        "param_keys": ("rsi_period", "rsi_buy_below", "rsi_sell_above"),
        "default_params": {"rsi_period": 14, "rsi_buy_below": 35.0, "rsi_sell_above": 65.0},
        "default_signal": {
            "buy": {"rule": "rsi_lte", "threshold_key": "rsi_buy_below"},
            "sell": {"rule": "rsi_gte", "threshold_key": "rsi_sell_above"},
        },
        "default_weight": 1.0,
    },
    {
        "id": "macd",
        "name": "MACD",
        "family": "momentum",
        "value_keys": ("macd", "macd_signal", "macd_hist"),
        "param_keys": ("macd_fast", "macd_slow", "macd_signal"),
        "default_params": {"macd_fast": 12, "macd_slow": 26, "macd_signal": 9},
        "default_signal": {
            "buy": {"rule": "macd_hist_pos"},
            "sell": {"rule": "macd_hist_neg"},
        },
        "default_weight": 1.0,
    },
    {
        "id": "bollinger",
        "name": "Bollinger Bands",
        "family": "volatility",
        "value_keys": ("bb_mid", "bb_upper", "bb_lower"),
        "param_keys": ("bb_period", "bb_std"),
        "default_params": {"bb_period": 20, "bb_std": 2.0},
        "default_signal": {
            "buy": {"rule": "close_lte_bb_lower"},
            "sell": {"rule": "close_gte_bb_upper"},
        },
        "default_weight": 0.8,
    },
    {
        "id": "atr",
        "name": "ATR",
        "family": "volatility",
        "value_keys": ("atr",),
        "param_keys": ("atr_period",),
        "default_params": {"atr_period": 14},
        "default_signal": {
            "buy": {"rule": "none"},
            "sell": {"rule": "none"},
        },
        "default_weight": 0.5,
        "note": "Volatility context — no direct buy/sell by default",
    },
    {
        "id": "volume",
        "name": "Volume MA",
        "family": "volume",
        "value_keys": ("volume", "volume_ma"),
        "param_keys": ("volume_ma",),
        "default_params": {"volume_ma": 20},
        "default_signal": {
            "buy": {"rule": "volume_expansion", "ratio": 1.2},
            "sell": {"rule": "volume_expansion", "ratio": 1.2},
        },
        "default_weight": 0.7,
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
        out[item["id"]] = {
            "id": item["id"],
            "name": item["name"],
            "enabled": True,
            "timeframe": "5m",
            "source": "close",
            "params": dict(item["default_params"]),
            "signal_conditions": deepcopy(item["default_signal"]),
            "weight": float(item["default_weight"]),
            "family": item["family"],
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
    active_tf = str((entries.get("ema") or entries.get("rsi") or {}).get("timeframe") or cfg.active_timeframe or "5m")
    return IndicatorConfig(
        ema_fast=int(params.get("ema_fast", cfg.ema_fast)),
        ema_slow=int(params.get("ema_slow", cfg.ema_slow)),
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
        source=src if src in INDICATOR_SOURCES else "close",
        active_timeframe=active_tf,
        timeframes=tuple(cfg.timeframes) if cfg.timeframes else DEFAULT_INDICATOR_TIMEFRAMES,
        enabled=enabled,
        weights=weights,
        indicators=entries,
    ).normalized()


def load_indicator_settings(base: IndicatorConfig | None = None) -> IndicatorConfig:
    cfg = (base or IndicatorConfig()).normalized()
    path = _settings_path()
    if not path.is_file():
        # Ensure entries exist even without file
        if not cfg.indicators:
            cfg.indicators = default_indicator_entries()
            cfg.enabled = {k: True for k in cfg.indicators}
            cfg.weights = {k: float(v.get("weight", 1.0)) for k, v in cfg.indicators.items()}
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return cfg
    entries = _merge_entries(raw)
    # Flat param overrides (legacy admin save)
    flat_keys = (
        "ema_fast",
        "ema_slow",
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
    return merged.normalized()


def save_indicator_settings(cfg: IndicatorConfig) -> IndicatorConfig:
    c = cfg.normalized()
    if not c.indicators:
        c.indicators = default_indicator_entries()
    path = _settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = c.as_dict()
    payload["updated_at"] = time.time()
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
        entry = entries.get(iid) or {}
        if not entry.get("enabled", True):
            return
        out.append(
            {
                "indicator_id": iid,
                "name": entry.get("name") or iid,
                "kind": kind,  # buy | sell | context
                "code": code,
                "detail": detail,
                "weight": float(entry.get("weight") or cfg.weights.get(iid) or 1.0),
                "value": {k: values.get(k) for k in (next((c["value_keys"] for c in INDICATOR_CATALOG if c["id"] == iid), ()))},
                "candle_close_ts": ts,
                "spot_only": True,
            }
        )

    # EMA
    ema_f, ema_s = values.get("ema_fast"), values.get("ema_slow")
    if ema_f is not None and ema_s is not None:
        if ema_f > ema_s:
            _add("ema", "buy", "ema_fast_above_slow", f"EMA{cfg.ema_fast}>{cfg.ema_slow}")
        elif ema_f < ema_s:
            _add("ema", "sell", "ema_fast_below_slow", f"EMA{cfg.ema_fast}<{cfg.ema_slow}")

    # RSI
    rsi = values.get("rsi")
    if rsi is not None:
        if rsi <= cfg.rsi_buy_below:
            _add("rsi", "buy", "rsi_oversold", f"RSI {rsi:.2f} <= {cfg.rsi_buy_below}")
        elif rsi >= cfg.rsi_sell_above:
            _add("rsi", "sell", "rsi_overbought", f"RSI {rsi:.2f} >= {cfg.rsi_sell_above}")

    # MACD
    hist = values.get("macd_hist")
    if hist is not None:
        if hist > 0:
            _add("macd", "buy", "macd_hist_pos", f"MACD hist {hist:.6f} > 0")
        elif hist < 0:
            _add("macd", "sell", "macd_hist_neg", f"MACD hist {hist:.6f} < 0")

    # Bollinger
    bb_u, bb_l = values.get("bb_upper"), values.get("bb_lower")
    if close is not None and bb_l is not None and close <= bb_l:
        _add("bollinger", "buy", "close_lte_bb_lower", f"close {close:.4f} <= lower {bb_l:.4f}")
    if close is not None and bb_u is not None and close >= bb_u:
        _add("bollinger", "sell", "close_gte_bb_upper", f"close {close:.4f} >= upper {bb_u:.4f}")

    # Volume expansion (context / confirmation)
    vol, vol_ma = values.get("volume"), values.get("volume_ma")
    if vol is not None and vol_ma and vol_ma > 0 and (vol / vol_ma) >= 1.2:
        _add("volume", "context", "volume_expansion", f"vol/ma = {vol / vol_ma:.2f}")

    # ATR context
    atr = values.get("atr")
    if atr is not None:
        entry = entries.get("atr") or {}
        if entry.get("enabled", True):
            out.append(
                {
                    "indicator_id": "atr",
                    "name": "ATR",
                    "kind": "context",
                    "code": "atr_level",
                    "detail": f"ATR {atr:.6f}",
                    "weight": float(entry.get("weight") or 0.5),
                    "value": {"atr": atr},
                    "candle_close_ts": ts,
                    "spot_only": True,
                }
            )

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
