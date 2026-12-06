"""PRD §5.5 helpers — apply drawing rules + persist non-repainting history."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.regression_history import (
    build_drawing_rules_payload,
    commit_confirmed_signals,
    commit_drawing_frame,
    load_history,
)


def _candle_close_ts(candles: list[dict[str, float]]) -> int:
    if not candles:
        return 0
    ts = float(candles[-1].get("ts") or 0)
    return int(ts // 1000) if ts > 1e12 else int(ts)


def apply_regression_drawing_rules(
    *,
    symbol: str,
    interval: str,
    closed_candles: list[dict[str, float]],
    regression: dict[str, Any],
    channel_signals: dict[str, Any] | None = None,
    lookback: int | None = None,
    lookback_changed: bool = False,
    persist: bool = True,
) -> dict[str, Any]:
    """Update live drawing metadata and commit immutable signal snapshots.

    Uses only closed candles (caller must pass the closed set) — no future leakage.
    """
    channel_signals = channel_signals or regression.get("channel_signals") or {}
    lb = int(lookback or regression.get("lookback") or (regression.get("config") or {}).get("lookback") or 100)
    close_ts = _candle_close_ts(closed_candles)

    commit_meta: dict[str, Any] = {"added": 0, "skipped_existing": 0}
    frame_meta: dict[str, Any] = {}
    if persist and regression.get("ready") and closed_candles:
        trigger = "lookback_change" if lookback_changed else "closed_candle"
        frame_meta = commit_drawing_frame(
            symbol=symbol,
            interval=interval,
            candle_close_ts=close_ts,
            regression=regression,
            lookback=lb,
            trigger=trigger,
        )
        signals = list(channel_signals.get("signals") or [])
        if signals:
            commit_meta = commit_confirmed_signals(
                symbol=symbol,
                interval=interval,
                candle_close_ts=close_ts,
                signals=signals,
                regression=regression,
                closed_candle_only=True,
            )

    hist = load_history(limit=300)
    drawing_rules = build_drawing_rules_payload(
        regression=regression,
        channel_signals=channel_signals,
        symbol=symbol,
        interval=interval,
        candle_close_ts=close_ts,
        lookback=lb,
        lookback_changed=lookback_changed,
        history=hist,
    )
    # Chart markers from protected history + live events
    history_markers: list[dict[str, Any]] = []
    for snap in drawing_rules.get("history", {}).get("latest_snapshots") or []:
        sig = snap.get("signal") or {}
        code = sig.get("code") or ""
        kind = sig.get("kind") or ""
        ts = int(snap.get("candle_close_ts") or 0)
        if not ts:
            continue
        if kind == "buy" or "reclaim" in code or code.endswith("_up") or "retest_support" in code:
            history_markers.append(
                {
                    "time": ts,
                    "position": "belowBar",
                    "color": "#2f9e7b",
                    "shape": "arrowUp",
                    "text": code.replace("_", " ")[:28],
                    "snapshot_id": snap.get("snapshot_id"),
                    "repaint_protected": True,
                }
            )
        else:
            history_markers.append(
                {
                    "time": ts,
                    "position": "aboveBar",
                    "color": "#d64545",
                    "shape": "arrowDown",
                    "text": code.replace("_", " ")[:28],
                    "snapshot_id": snap.get("snapshot_id"),
                    "repaint_protected": True,
                }
            )

    return {
        **regression,
        "channel_signals": channel_signals,
        "drawing_rules": drawing_rules,
        "history_markers": history_markers,
        "history_commit": commit_meta,
        "drawing_frame": (frame_meta or {}).get("frame"),
        "sections": list(
            dict.fromkeys(
                list(regression.get("sections") or [])
                + [
                    "5.4_regression_channel_trading_signals",
                    "5.5_regression_drawing_rules",
                ]
            )
        ),
        "section": "5.5_regression_drawing_rules",
    }
