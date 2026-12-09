"""1-minute strong-candle entry gate for VBR (strong-break + retouch).

1h HH/LL + vol≥1.5× remains the setup. Place only when a strong 1m candle
confirms the side (continuation after break, or bounce after level retouch).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Literal

from futures_ai_bot.analysis.breakout_retest import VbrSnapshot, _t_sec

Side = Literal["BUY", "SELL"]


def is_strong_1m_candle(
    bar: dict[str, Any],
    *,
    side: Side,
    min_body_frac: float = 0.55,
) -> bool:
    """Strong directional 1m candle: large body in side direction."""
    o = float(bar.get("open") or 0)
    h = float(bar.get("high") or 0)
    l = float(bar.get("low") or 0)
    c = float(bar.get("close") or 0)
    if min(o, h, l, c) <= 0 or h < l:
        return False
    rng = h - l
    if rng <= 0:
        return False
    body = abs(c - o)
    if body / rng < float(min_body_frac):
        return False
    if side == "BUY":
        # Bullish close, finishes in upper half of range
        return c > o and c >= l + 0.55 * rng
    # Bearish close, finishes in lower half
    return c < o and c <= h - 0.55 * rng


def _bars_after(
    candles_1m: list[dict[str, Any]],
    *,
    after_ts: int,
    include_forming: bool = True,
) -> list[dict[str, Any]]:
    if not candles_1m:
        return []
    closed = candles_1m[:-1] if len(candles_1m) > 1 else list(candles_1m)
    out = [b for b in closed if _t_sec(b.get("open_time")) >= int(after_ts)]
    if include_forming and len(candles_1m) > 1:
        form = candles_1m[-1]
        if _t_sec(form.get("open_time")) >= int(after_ts):
            out.append(form)
    return out


def find_strong_1m(
    candles_1m: list[dict[str, Any]],
    *,
    side: Side,
    after_ts: int,
    min_body_frac: float = 0.55,
    lookback: int = 12,
) -> dict[str, Any] | None:
    """Newest strong 1m candle on ``side`` at/after ``after_ts`` (within lookback)."""
    bars = _bars_after(candles_1m, after_ts=after_ts, include_forming=True)
    if not bars:
        return None
    window = bars[-max(1, int(lookback)) :]
    for bar in reversed(window):
        if is_strong_1m_candle(bar, side=side, min_body_frac=min_body_frac):
            return {
                "time": _t_sec(bar.get("open_time")),
                "open": float(bar.get("open") or 0),
                "high": float(bar.get("high") or 0),
                "low": float(bar.get("low") or 0),
                "close": float(bar.get("close") or 0),
            }
    return None


def find_1m_retouch_strong(
    candles_1m: list[dict[str, Any]],
    *,
    side: Side,
    after_ts: int,
    zone_low: float,
    zone_high: float,
    min_body_frac: float = 0.55,
    lookback: int = 30,
) -> dict[str, Any] | None:
    """Retouch: 1m wick tags VBR zone, then same/next bar is strong in place side."""
    bars = _bars_after(candles_1m, after_ts=after_ts, include_forming=True)
    if len(bars) < 1:
        return None
    window = bars[-max(2, int(lookback)) :]
    zlo = float(zone_low)
    zhi = float(zone_high)
    pad = max(0.0, (zhi - zlo) * 0.25)
    for i, bar in enumerate(window):
        lo = float(bar.get("low") or 0)
        hi = float(bar.get("high") or 0)
        tagged = False
        if side == "BUY":
            # After HH break, retouch dips into/near zone from above
            tagged = lo <= zhi + pad and lo >= zlo - pad
        else:
            tagged = hi >= zlo - pad and hi <= zhi + pad
        if not tagged:
            continue
        # Strong bounce on touch bar or next bar
        candidates = [bar]
        if i + 1 < len(window):
            candidates.append(window[i + 1])
        for cand in candidates:
            if is_strong_1m_candle(cand, side=side, min_body_frac=min_body_frac):
                return {
                    "time": _t_sec(cand.get("open_time")),
                    "touch_time": _t_sec(bar.get("open_time")),
                    "open": float(cand.get("open") or 0),
                    "high": float(cand.get("high") or 0),
                    "low": float(cand.get("low") or 0),
                    "close": float(cand.get("close") or 0),
                    "path": "retouch",
                }
    return None


def apply_1m_entry_gate(
    snap: VbrSnapshot,
    candles_1m: list[dict[str, Any]] | None,
    *,
    enabled: bool = True,
    min_body_frac: float = 0.55,
    lookback_break: int = 12,
    lookback_retouch: int = 30,
) -> VbrSnapshot:
    """Require strong 1m confirm for place; allow 1m retouch promote when waiting."""
    if not enabled:
        return snap
    if snap.side not in {"BUY", "SELL"}:
        return snap
    side: Side = snap.side  # type: ignore[assignment]
    candles = list(candles_1m or [])
    after = int(snap.break_time or 0)
    if after <= 0 and snap.level and snap.level.get("time"):
        after = int(snap.level.get("time") or 0)

    # --- Already ENTRY from 1h path: still need 1m strong candle ---
    if snap.ok and snap.state == "ENTRY_SIGNAL":
        hit = find_strong_1m(
            candles,
            side=side,
            after_ts=after,
            min_body_frac=min_body_frac,
            lookback=lookback_break,
        )
        if hit is None:
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH" if str(snap.reason) == "vbr_strong_break" else "RETEST_TOUCH",
                reason="waiting_1m_strong",
                rejects=("waiting_1m_strong_candle",),
                notes=tuple([*snap.notes, "need_1m_strong", f"side={side}"]),
                confirm_time=None,
                score=0.0,
            )
        markers = list(snap.markers or [])
        markers.append(
            {
                "time": hit["time"],
                "price": hit["close"],
                "position": "belowBar" if side == "BUY" else "aboveBar",
                "color": "#3ecf8e" if side == "BUY" else "#f07178",
                "shape": "arrowUp" if side == "BUY" else "arrowDown",
                "text": "1m",
                "kind": "vbr",
                "side": side,
            }
        )
        path_note = (
            "1m_strong_break"
            if str(snap.reason) == "vbr_strong_break"
            else "1m_strong_retest"
        )
        return replace(
            snap,
            ok=True,
            confirm_time=int(hit["time"]),
            confirm_tf="1m",
            notes=tuple([*snap.notes, path_note, "1m_entry_gate"]),
            markers=markers,
            reason=(
                "vbr_strong_break_1m"
                if str(snap.reason) == "vbr_strong_break"
                else "vbr_retest_hold_1m"
            ),
        )

    # --- Armed break, waiting: try 1m retouch + strong ---
    waiting = snap.reason in {
        "vbr_waiting_retest",
        "vbr_waiting_hold",
        "vbr_retest_disabled",
        "waiting_1m_strong",
    } or snap.state in {"BREAK_WATCH", "RETEST_TOUCH"}
    if (
        waiting
        and not snap.ok
        and snap.zone_low is not None
        and snap.zone_high is not None
        and after > 0
    ):
        hit = find_1m_retouch_strong(
            candles,
            side=side,
            after_ts=after,
            zone_low=float(snap.zone_low),
            zone_high=float(snap.zone_high),
            min_body_frac=min_body_frac,
            lookback=lookback_retouch,
        )
        if hit is None:
            # Still waiting — keep setup; annotate 1m wait if break already seen
            if snap.break_time and "need_1m_or_retouch" not in snap.notes:
                return replace(
                    snap,
                    notes=tuple([*snap.notes, "need_1m_or_retouch"]),
                    confirm_tf="1m",
                )
            return replace(snap, confirm_tf="1m")

        markers = list(snap.markers or [])
        markers.append(
            {
                "time": hit["touch_time"],
                "price": float(snap.level["price"]) if snap.level else hit["close"],
                "position": "belowBar" if side == "BUY" else "aboveBar",
                "color": "#61afef",
                "shape": "circle",
                "text": "RETOUCH",
                "kind": "vbr",
                "side": side,
            }
        )
        markers.append(
            {
                "time": hit["time"],
                "price": hit["close"],
                "position": "belowBar" if side == "BUY" else "aboveBar",
                "color": "#3ecf8e" if side == "BUY" else "#f07178",
                "shape": "arrowUp" if side == "BUY" else "arrowDown",
                "text": "1m",
                "kind": "vbr",
                "side": side,
            }
        )
        score = 84.0
        if float(snap.break_volume_ratio or 0) >= 2.0:
            score += 4.0
        return replace(
            snap,
            ok=True,
            state="ENTRY_SIGNAL",
            reason="vbr_1m_retouch",
            rejects=(),
            notes=tuple(
                [
                    *snap.notes,
                    "break_ok",
                    "1m_retouch",
                    "1m_strong_entry",
                    f"vol={float(snap.break_volume_ratio or 0):.2f}",
                ]
            ),
            score=round(min(96.0, score), 1),
            retest_time=int(hit["touch_time"]),
            confirm_time=int(hit["time"]),
            confirm_tf="1m",
            markers=markers,
        )

    return snap
