"""PRD §5.5 — Regression Drawing Rules + non-repainting history.

- Rolling window only (no future-data leakage).
- Confirmed signal snapshots keep original calculation/drawing data.
- New candles must not rewrite past confirmed snapshots.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any


def _history_path() -> Path:
    raw = (
        os.getenv("REGRESSION_HISTORY_PATH")
        or os.getenv("REGRESSION_SETTINGS_PATH")
        or os.getenv("STATUS_PATH")
        or "/opt/spot-ta-bot/data/status.json"
    )
    base = Path(raw).resolve()
    if base.suffix:
        base = base.parent
    return base / "regression_history.json"


def _ts_sec(ts: float | int) -> int:
    t = float(ts or 0)
    return int(t // 1000) if t > 1e12 else int(t)


def load_history(*, limit: int = 500) -> dict[str, Any]:
    path = _history_path()
    if not path.is_file():
        return {"ok": True, "snapshots": [], "drawings": [], "updated_at": None}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return {"ok": True, "snapshots": [], "drawings": [], "updated_at": None}
    snaps = list(raw.get("snapshots") or [])
    drawings = list(raw.get("drawings") or [])
    if limit and len(snaps) > limit:
        snaps = snaps[-limit:]
    if limit and len(drawings) > limit:
        drawings = drawings[-limit:]
    return {
        "ok": True,
        "snapshots": snaps,
        "drawings": drawings,
        "updated_at": raw.get("updated_at"),
        "path": str(path),
    }


def _save(payload: dict[str, Any]) -> None:
    path = _history_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload["updated_at"] = time.time()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    tmp.replace(path)


def _snapshot_key(symbol: str, interval: str, candle_close_ts: int, code: str) -> str:
    return f"{symbol}|{interval}|{candle_close_ts}|{code}"


def _freeze_drawing(reg: dict[str, Any]) -> dict[str, Any]:
    """Freeze the drawing series used at confirmation time (immutable snapshot)."""
    ch = reg.get("regression_channel") or reg.get("channel") or {}
    pts = ch.get("points") or {}
    mid = pts.get("middle") or (reg.get("regression_line") or {}).get("points") or []
    upper = pts.get("upper") or []
    lower = pts.get("lower") or []

    def _slim(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for p in points:
            out.append({"time": int(p.get("time") or 0), "value": float(p.get("value") or 0), "x": p.get("x")})
        return out

    return {
        "middle": _slim(mid),
        "upper": _slim(upper),
        "lower": _slim(lower),
        "lookback": reg.get("lookback"),
        "window_start_ts": reg.get("window_start_ts"),
        "window_end_ts": reg.get("window_end_ts"),
    }


def _freeze_calculation(reg: dict[str, Any], *, lookback: int | None = None) -> dict[str, Any]:
    ta = reg.get("trend_analysis") or {}
    dist = reg.get("distance_to_regression") or {}
    ch = reg.get("regression_channel") or reg.get("channel") or {}
    return {
        "b0": reg.get("b0"),
        "b1": reg.get("b1"),
        "r_squared": reg.get("r_squared"),
        "residual_std": reg.get("residual_std"),
        "residual_std_channel": ch.get("residual_std_channel"),
        "slope_normalized": ta.get("slope_normalized"),
        "slope_normalized_bps": ta.get("slope_normalized_bps") or reg.get("slope_bps_per_bar"),
        "normalization": ta.get("normalization"),
        "classification": reg.get("classification") or ta.get("classification"),
        "trend": reg.get("trend"),
        "distance_to_regression": dist,
        "channel_levels": {
            "upper": ch.get("upper_end"),
            "middle": (reg.get("trendline") or {}).get("end") or ch.get("middle_end"),
            "lower": ch.get("lower_end"),
            "upper_deviation": ch.get("upper_deviation"),
            "lower_deviation": ch.get("lower_deviation"),
        },
        "lookback": lookback or reg.get("lookback"),
        "config": reg.get("config"),
        "window_start_ts": reg.get("window_start_ts"),
        "window_end_ts": reg.get("window_end_ts"),
        "no_future_leakage": True,
        "rolling_window": True,
    }


def commit_confirmed_signals(
    *,
    symbol: str,
    interval: str,
    candle_close_ts: int,
    signals: list[dict[str, Any]],
    regression: dict[str, Any],
    closed_candle_only: bool = True,
) -> dict[str, Any]:
    """Append new confirmed signals without repainting existing snapshots.

    If the same (symbol, interval, candle_close_ts, code) already exists, it is
    left untouched — even if the live rolling channel has moved.
    """
    if not closed_candle_only:
        raise ValueError("future_leakage_forbidden: only closed candles may confirm signals")
    if not signals:
        return {"ok": True, "added": 0, "skipped_existing": 0, "snapshots": []}

    hist = load_history(limit=5000)
    existing = {
        _snapshot_key(
            s.get("symbol") or "",
            s.get("interval") or "",
            int(s.get("candle_close_ts") or 0),
            (s.get("signal") or {}).get("code") or "",
        )
        for s in hist["snapshots"]
    }
    added = 0
    skipped = 0
    new_rows: list[dict[str, Any]] = []
    drawing = _freeze_drawing(regression)
    calc = _freeze_calculation(regression)
    ts = _ts_sec(candle_close_ts)

    for sig in signals:
        code = str(sig.get("code") or "")
        if not code:
            continue
        key = _snapshot_key(symbol, interval, ts, code)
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
            "signal": dict(sig),
            "calculation": calc,
            "drawing": drawing,
            "created_at": time.time(),
            "section": "5.5_regression_drawing_rules",
        }
        hist["snapshots"].append(row)
        existing.add(key)
        new_rows.append(row)
        added += 1

    # Cap history
    if len(hist["snapshots"]) > 2000:
        hist["snapshots"] = hist["snapshots"][-2000:]
    _save({"snapshots": hist["snapshots"], "drawings": hist.get("drawings") or []})
    return {"ok": True, "added": added, "skipped_existing": skipped, "snapshots": new_rows}


def commit_drawing_frame(
    *,
    symbol: str,
    interval: str,
    candle_close_ts: int,
    regression: dict[str, Any],
    lookback: int,
    trigger: str = "closed_candle",
) -> dict[str, Any]:
    """Save a live drawing frame for review (does not alter signal snapshots)."""
    hist = load_history(limit=5000)
    frame = {
        "frame_id": str(uuid.uuid4()),
        "symbol": symbol,
        "interval": interval,
        "candle_close_ts": _ts_sec(candle_close_ts),
        "trigger": trigger,  # closed_candle | lookback_change
        "lookback": lookback,
        "drawing": _freeze_drawing(regression),
        "calculation": _freeze_calculation(regression, lookback=lookback),
        "classification": regression.get("classification"),
        "created_at": time.time(),
        "section": "5.5_regression_drawing_rules",
    }
    drawings = list(hist.get("drawings") or [])
    # Keep one frame per (symbol, interval, candle_close_ts, lookback, trigger)
    key = (
        frame["symbol"],
        frame["interval"],
        frame["candle_close_ts"],
        frame["lookback"],
        frame["trigger"],
    )
    drawings = [
        d
        for d in drawings
        if (
            d.get("symbol"),
            d.get("interval"),
            d.get("candle_close_ts"),
            d.get("lookback"),
            d.get("trigger"),
        )
        != key
    ]
    drawings.append(frame)
    if len(drawings) > 500:
        drawings = drawings[-500:]
    _save({"snapshots": hist.get("snapshots") or [], "drawings": drawings})
    return {"ok": True, "frame": frame}


def extract_event_points(channel_signals: dict[str, Any], candle_close_ts: int) -> dict[str, Any]:
    """Identify breakout / retest marker points for the current closed candle."""
    ts = _ts_sec(candle_close_ts)
    levels = channel_signals.get("channel_levels") or {}
    breakouts: list[dict[str, Any]] = []
    retests: list[dict[str, Any]] = []
    for sig in channel_signals.get("signals") or []:
        code = sig.get("code") or ""
        marker = {
            "time": ts,
            "code": code,
            "kind": sig.get("kind"),
            "side_hint": sig.get("side_hint"),
            "price_hint": levels.get("upper")
            if "upper" in code or "breakout_up" in code
            else levels.get("lower")
            if "lower" in code or "breakout_down" in code
            else levels.get("middle"),
        }
        if "breakout" in code:
            breakouts.append(marker)
        if "retest" in code:
            retests.append(marker)
    return {"breakout_points": breakouts, "retest_points": retests}


def build_drawing_rules_payload(
    *,
    regression: dict[str, Any],
    channel_signals: dict[str, Any] | None = None,
    symbol: str,
    interval: str,
    candle_close_ts: int,
    lookback: int,
    lookback_changed: bool = False,
    history: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """§5.5 drawing-rules status for admin/chart (live + history meta)."""
    channel_signals = channel_signals or {}
    ta = regression.get("trend_analysis") or {}
    dist = regression.get("distance_to_regression") or {}
    events = extract_event_points(channel_signals, candle_close_ts)
    hist = history or load_history(limit=200)
    sym_snaps = [
        s
        for s in hist.get("snapshots") or []
        if s.get("symbol") == symbol and s.get("interval") == interval
    ]
    classification = regression.get("classification") or ta.get("classification")
    label = None
    if classification == "bullish":
        label = {"text": "Bullish Regression", "tone": "bullish"}
    elif classification == "bearish":
        label = {"text": "Bearish Regression", "tone": "bearish"}
    elif classification == "sideways":
        label = {"text": "Sideways Regression", "tone": "sideways"}

    return {
        "section": "5.5_regression_drawing_rules",
        "rules": {
            "auto_update_on_closed_candle": True,
            "recalculate_on_lookback_change": True,
            "draw_central_regression_line": True,
            "draw_upper_lower_channel": True,
            "identify_breakout_points": True,
            "identify_retest_points": True,
            "display_trend_labels": True,
            "display_slope_and_r_squared": True,
            "display_distance_from_baseline": True,
            "save_historical_signal_and_drawing_data": True,
            "rolling_historical_window": True,
            "no_future_data_leakage": True,
            "no_repaint_confirmed_signals": True,
        },
        "trigger": "lookback_change" if lookback_changed else "closed_candle",
        "lookback": lookback,
        "candle_close_ts": _ts_sec(candle_close_ts),
        "labels": label,
        "metrics_display": {
            "classification": classification,
            "slope": regression.get("b1") or regression.get("slope"),
            "slope_normalized": ta.get("slope_normalized"),
            "slope_normalized_bps": ta.get("slope_normalized_bps") or regression.get("slope_bps_per_bar"),
            "r_squared": regression.get("r_squared"),
            "distance_absolute": dist.get("absolute"),
            "distance_bps": dist.get("bps"),
            "distance_pct": dist.get("pct"),
        },
        "breakout_points": events["breakout_points"],
        "retest_points": events["retest_points"],
        "history": {
            "signal_snapshots": len(sym_snaps),
            "drawing_frames": len(
                [
                    d
                    for d in (hist.get("drawings") or [])
                    if d.get("symbol") == symbol and d.get("interval") == interval
                ]
            ),
            "latest_snapshots": sym_snaps[-10:],
        },
        "note": (
            "Confirmed historical signals keep their original calculation/drawing snapshot. "
            "Rolling-window channel updates do not rewrite past confirmations."
        ),
    }
