"""VBR entry gate: strong **5m** candle for break + retouch (no 1m).

1h HH/LL + vol≥1.5× arms the setup.
- Strong-break place: strong 5m continuation candle
- Retouch place: zone tag + strong 5m confirmation candle
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Literal

from futures_ai_bot.analysis.breakout_retest import VbrSnapshot, _t_sec

Side = Literal["BUY", "SELL"]


def is_strong_candle(
    bar: dict[str, Any],
    *,
    side: Side,
    min_body_frac: float = 0.55,
) -> bool:
    """Strong directional candle: large body in side direction."""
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
        return c > o and c >= l + 0.55 * rng
    return c < o and c <= h - 0.55 * rng


# Back-compat alias
is_strong_1m_candle = is_strong_candle


def _bars_after(
    candles: list[dict[str, Any]],
    *,
    after_ts: int,
    include_forming: bool = True,
) -> list[dict[str, Any]]:
    if not candles:
        return []
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    out = [b for b in closed if _t_sec(b.get("open_time")) >= int(after_ts)]
    if include_forming and len(candles) > 1:
        form = candles[-1]
        if _t_sec(form.get("open_time")) >= int(after_ts):
            out.append(form)
    return out


def find_strong_candle(
    candles: list[dict[str, Any]],
    *,
    side: Side,
    after_ts: int,
    min_body_frac: float = 0.55,
    lookback: int = 12,
) -> dict[str, Any] | None:
    """Newest strong candle on ``side`` at/after ``after_ts`` (within lookback)."""
    bars = _bars_after(candles, after_ts=after_ts, include_forming=True)
    if not bars:
        return None
    window = bars[-max(1, int(lookback)) :]
    for bar in reversed(window):
        if is_strong_candle(bar, side=side, min_body_frac=min_body_frac):
            return {
                "time": _t_sec(bar.get("open_time")),
                "open": float(bar.get("open") or 0),
                "high": float(bar.get("high") or 0),
                "low": float(bar.get("low") or 0),
                "close": float(bar.get("close") or 0),
            }
    return None


find_strong_1m = find_strong_candle


def find_retouch_strong(
    candles: list[dict[str, Any]],
    *,
    side: Side,
    after_ts: int,
    zone_low: float,
    zone_high: float,
    min_body_frac: float = 0.55,
    lookback: int = 24,
) -> dict[str, Any] | None:
    """Retouch: wick tags VBR zone, then same/next bar is strong in place side."""
    bars = _bars_after(candles, after_ts=after_ts, include_forming=True)
    if len(bars) < 1:
        return None
    window = bars[-max(2, int(lookback)) :]
    zlo = float(zone_low)
    zhi = float(zone_high)
    pad = max(0.0, (zhi - zlo) * 0.25)
    for i, bar in enumerate(window):
        lo = float(bar.get("low") or 0)
        hi = float(bar.get("high") or 0)
        if side == "BUY":
            tagged = lo <= zhi + pad and lo >= zlo - pad
        else:
            tagged = hi >= zlo - pad and hi <= zhi + pad
        if not tagged:
            continue
        candidates = [bar]
        if i + 1 < len(window):
            candidates.append(window[i + 1])
        for cand in candidates:
            if is_strong_candle(cand, side=side, min_body_frac=min_body_frac):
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


find_1m_retouch_strong = find_retouch_strong


def apply_1m_entry_gate(
    snap: VbrSnapshot,
    candles_1m: list[dict[str, Any]] | None,
    *,
    candles_retouch: list[dict[str, Any]] | None = None,
    enabled: bool = True,
    min_body_frac: float = 0.55,
    lookback_break: int = 12,
    lookback_retouch: int = 24,
    break_tf: str = "5m",
    retouch_tf: str = "5m",
) -> VbrSnapshot:
    """5m strong-candle confirm for strong-break and retouch/retest place."""
    if not enabled:
        return snap
    if snap.side not in {"BUY", "SELL"}:
        return snap
    side: Side = snap.side  # type: ignore[assignment]
    break_candles = list(candles_1m or [])
    retouch_candles = list(candles_retouch if candles_retouch is not None else break_candles)
    after = int(snap.break_time or 0)
    if after <= 0 and snap.level and snap.level.get("time"):
        after = int(snap.level.get("time") or 0)

    reason0 = str(snap.reason or "")
    is_retest_entry = reason0 in {
        "vbr_retest_hold",
        "vbr_retest_hold_1m",
        "vbr_retest_hold_5m",
        "vbr_1m_retouch",
        "vbr_5m_retouch",
    }

    def _in_entry_zone(px: float) -> bool:
        if snap.zone_low is None or snap.zone_high is None:
            return True
        return float(snap.zone_low) <= float(px) <= float(snap.zone_high)

    level_px = float((snap.level or {}).get("price") or 0)

    # --- Already ENTRY from 1h path ---
    if snap.ok and snap.state == "ENTRY_SIGNAL":
        if is_retest_entry:
            hit = find_strong_candle(
                retouch_candles,
                side=side,
                after_ts=after,
                min_body_frac=min_body_frac,
                lookback=lookback_retouch,
            )
            label = retouch_tf
            ok_reason = "vbr_retest_hold_5m"
            path_note = "5m_strong_retest"
        else:
            hit = find_strong_candle(
                break_candles,
                side=side,
                after_ts=after,
                min_body_frac=min_body_frac,
                lookback=lookback_break,
            )
            label = break_tf
            ok_reason = "vbr_strong_break_5m"
            path_note = "5m_strong_break"

        if hit is None:
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH" if reason0 == "vbr_strong_break" else "RETEST_TOUCH",
                reason="waiting_5m_confirm",
                rejects=("waiting_5m_confirm_candle",),
                notes=tuple([*snap.notes, f"need_{label}_strong", f"side={side}"]),
                confirm_time=None,
                score=0.0,
            )
        # Confirm candle must still be near HH/LL break level (no tip-chase)
        if not _in_entry_zone(float(hit["close"])):
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH",
                reason="vbr_entry_zone_missed",
                rejects=("left_entry_zone", "no_chase_past_hh_ll"),
                notes=tuple([*snap.notes, "5m_too_far_from_level", "wait_retouch_at_level"]),
                confirm_time=None,
                score=0.0,
                late_pump=True,
            )
        markers = list(snap.markers or [])
        markers.append(
            {
                "time": hit["time"],
                "price": level_px or hit["close"],
                "position": "belowBar" if side == "BUY" else "aboveBar",
                "color": "#3ecf8e" if side == "BUY" else "#f07178",
                "shape": "arrowUp" if side == "BUY" else "arrowDown",
                "text": label,
                "kind": "vbr",
                "side": side,
            }
        )
        return replace(
            snap,
            ok=True,
            confirm_time=int(hit["time"]),
            confirm_tf=label,
            notes=tuple([*snap.notes, path_note, "entry_gate", "near_hh_ll_level"]),
            markers=markers,
            reason=ok_reason,
        )

    # --- Armed break, waiting: try 5m retouch + strong ---
    waiting = snap.reason in {
        "vbr_waiting_retest",
        "vbr_waiting_hold",
        "vbr_retest_disabled",
        "vbr_entry_zone_missed",
        "waiting_1m_strong",
        "waiting_5m_confirm",
    } or snap.state in {"BREAK_WATCH", "RETEST_TOUCH"}
    if (
        waiting
        and not snap.ok
        and snap.zone_low is not None
        and snap.zone_high is not None
        and after > 0
    ):
        hit = find_retouch_strong(
            retouch_candles,
            side=side,
            after_ts=after,
            zone_low=float(snap.zone_low),
            zone_high=float(snap.zone_high),
            min_body_frac=min_body_frac,
            lookback=lookback_retouch,
        )
        if hit is None:
            if snap.break_time and "need_5m_retouch" not in snap.notes:
                return replace(
                    snap,
                    notes=tuple([*snap.notes, "need_5m_retouch"]),
                    confirm_tf=retouch_tf,
                )
            return replace(snap, confirm_tf=retouch_tf)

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
                "text": retouch_tf,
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
            reason="vbr_5m_retouch",
            rejects=(),
            notes=tuple(
                [
                    *snap.notes,
                    "break_ok",
                    "5m_retouch",
                    "5m_confirm_entry",
                    f"vol={float(snap.break_volume_ratio or 0):.2f}",
                ]
            ),
            score=round(min(96.0, score), 1),
            retest_time=int(hit["touch_time"]),
            confirm_time=int(hit["time"]),
            confirm_tf=retouch_tf,
            markers=markers,
        )

    return snap
