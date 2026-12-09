"""VBR entry gate: strong **1m** candle for break + retouch.

1h HH/LL + vol≥1.5× arms the setup.
- Signal + place: only on that same 1m candle (expires in 60s)
- Forming 1m candle allowed so place can fire inside the minute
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


def place_band(
    *,
    level_px: float,
    max_place_pct: float = 0.0005,
) -> tuple[float, float]:
    """Hard place band: VBR level ± max_place_pct (default 0.05%)."""
    lvl = float(level_px or 0)
    if lvl <= 0:
        return (0.0, 0.0)
    pad = lvl * max(0.0005, float(max_place_pct))
    return (lvl - pad, lvl + pad)


def in_place_band(px: float, *, level_px: float, max_place_pct: float = 0.0005) -> bool:
    lo, hi = place_band(level_px=level_px, max_place_pct=max_place_pct)
    if lo <= 0 or hi <= 0:
        return False
    return float(lo) <= float(px) <= float(hi)


def retouch_band(
    *,
    level_px: float,
    zone_low: float | None = None,
    zone_high: float | None = None,
    atr: float | None = None,
    touch_pct: float = 0.004,
) -> tuple[float, float]:
    """Wider band for bounce *detection* only (not the hard place band)."""
    lvl = float(level_px or 0)
    if lvl <= 0:
        zlo = float(zone_low or 0)
        zhi = float(zone_high or 0)
        return (min(zlo, zhi), max(zlo, zhi))
    pads = [lvl * max(0.002, float(touch_pct))]
    if zone_low is not None and zone_high is not None:
        pads.append(abs(float(zone_high) - float(zone_low)) * 0.5)
    if atr is not None and float(atr) > 0:
        pads.append(float(atr) * 0.25)
    pad = max(pads)
    return (lvl - pad, lvl + pad)


def find_retouch_strong(
    candles: list[dict[str, Any]],
    *,
    side: Side,
    after_ts: int,
    zone_low: float,
    zone_high: float,
    min_body_frac: float = 0.45,
    lookback: int = 48,
    level_px: float | None = None,
    atr: float | None = None,
    touch_pct: float = 0.004,
    closed_only: bool = True,
    max_place_pct: float = 0.0005,
) -> dict[str, Any] | None:
    """Bounce-back: wick tags HH/LL band, then strong closed candle in place side."""
    bars = _bars_after(candles, after_ts=after_ts, include_forming=not closed_only)
    if closed_only and candles and len(candles) > 1:
        form_t = _t_sec(candles[-1].get("open_time"))
        bars = [b for b in bars if _t_sec(b.get("open_time")) != form_t]
    if len(bars) < 1:
        return None
    window = bars[-max(2, int(lookback)) :]
    lvl = float(level_px) if level_px is not None else (float(zone_low) + float(zone_high)) / 2.0
    zlo, zhi = retouch_band(
        level_px=lvl,
        zone_low=zone_low,
        zone_high=zone_high,
        atr=atr,
        touch_pct=touch_pct,
    )
    # Newest-first — old bounce must not hide a fresh 1m confirm
    # Signal does NOT require close inside ±0.05% (place gate is separate).
    for i in range(len(window) - 1, -1, -1):
        bar = window[i]
        lo = float(bar.get("low") or 0)
        hi = float(bar.get("high") or 0)
        if side == "BUY":
            tagged = lo <= zhi and lo >= zlo
        else:
            tagged = hi >= zlo and hi <= zhi
        if not tagged:
            continue
        candidates = [bar]
        if i + 1 < len(window):
            candidates.append(window[i + 1])
        for cand in reversed(candidates):
            if not is_strong_candle(cand, side=side, min_body_frac=min_body_frac):
                continue
            c = float(cand.get("close") or 0)
            # Strong 1m after tag = signal (no level reclaim / no ±0.05% close)
            return {
                "time": _t_sec(cand.get("open_time")),
                "touch_time": _t_sec(bar.get("open_time")),
                "open": float(cand.get("open") or 0),
                "high": float(cand.get("high") or 0),
                "low": float(cand.get("low") or 0),
                "close": c,
                "path": "retouch",
                "band_low": zlo,
                "band_high": zhi,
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
    retouch_body_frac: float | None = None,
    lookback_break: int = 12,
    lookback_retouch: int = 48,
    break_tf: str = "1m",
    retouch_tf: str = "1m",
    retouch_touch_pct: float = 0.004,
    max_place_pct: float = 0.0005,
    signal_max_age_sec: float = 60.0,
    human_mode: bool = False,
    human_zone_pct: float = 0.8,
    mark: float | None = None,
) -> VbrSnapshot:
    """1m strong-candle = SIGNAL+PLACE window (same minute only).

    Human mode: after break, wait until mark is near HH/LL, then accept a
    fresh strong 1m in-zone (no tip chase). Slightly longer age/lookback so
    pullback + confirm can both complete.
    """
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

    level_px = float((snap.level or {}).get("price") or 0)
    place_pct = max(0.0, float(max_place_pct))
    import time as _time

    now = float(_time.time())
    # Human pullback needs a bit more than one 60s candle to finish the dip
    max_age = max(5.0, float(signal_max_age_sec))
    if human_mode:
        max_age = max(max_age, 120.0)

    # Expire stale 1m confirms — signal is only that candle's minute
    if snap.confirm_time is not None:
        age0 = now - float(snap.confirm_time)
        if age0 > max_age:
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH" if snap.break_time else snap.state,
                reason="signal_1m_expired",
                rejects=("signal_1m_expired", "signal_stale"),
                notes=tuple(
                    [
                        *snap.notes,
                        "signal_1m_only",
                        f"confirm_age_sec={int(age0)}",
                        f"max_age_sec={int(max_age)}",
                    ]
                ),
                score=0.0,
            )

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
            ok_reason = "vbr_retest_hold_1m"
            path_note = "1m_strong_retest"
        else:
            hit = find_strong_candle(
                break_candles,
                side=side,
                after_ts=after,
                min_body_frac=min_body_frac,
                lookback=lookback_break,
            )
            label = break_tf
            ok_reason = "vbr_strong_break_1m"
            path_note = "1m_strong_break"

        if hit is None:
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH" if reason0 == "vbr_strong_break" else "RETEST_TOUCH",
                reason="waiting_1m_strong",
                rejects=("waiting_1m_strong_candle",),
                notes=tuple([*snap.notes, f"need_{label}_strong", f"side={side}"]),
                confirm_time=None,
                score=0.0,
            )
        age_hit = now - float(hit["time"])
        if age_hit > max_age:
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH" if reason0 == "vbr_strong_break" else "RETEST_TOUCH",
                reason="signal_1m_expired",
                rejects=("signal_1m_expired", "waiting_1m_strong_candle"),
                notes=tuple(
                    [*snap.notes, f"need_fresh_{label}", f"confirm_age_sec={int(age_hit)}"]
                ),
                confirm_time=None,
                score=0.0,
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
        confirm_t = int(hit["time"])
        break_t = int(snap.break_time or after or confirm_t)
        # One-place key is per 1m confirm — not the whole 1h break
        place_sid = f"{side}:vbr_break:{break_t}:1m:{confirm_t}"
        return replace(
            snap,
            ok=True,
            confirm_time=confirm_t,
            confirm_tf=label,
            signal_id=place_sid,
            notes=tuple(
                [
                    *snap.notes,
                    path_note,
                    "entry_gate",
                    "signal_1m_ok",
                    "signal_1m_only",
                    "place_same_1m_candle",
                    "one_place_per_1m",
                ]
            ),
            markers=markers,
            reason=ok_reason,
        )

    # --- Armed break, waiting: try 1m retouch + strong (forming candle OK) ---
    waiting = snap.reason in {
        "vbr_waiting_retest",
        "vbr_waiting_hold",
        "vbr_retest_disabled",
        "vbr_entry_zone_missed",
        "waiting_1m_strong",
        "waiting_5m_confirm",
        "signal_1m_expired",
        "waiting_pullback_to_level",
        "vbr_1m_human_zone",
    } or snap.state in {"BREAK_WATCH", "RETEST_TOUCH"}
    if (
        waiting
        and not snap.ok
        and snap.zone_low is not None
        and snap.zone_high is not None
        and after > 0
    ):
        r_frac = float(retouch_body_frac if retouch_body_frac is not None else 0.45)
        touch_pct = float(retouch_touch_pct)
        lb = min(3, max(2, int(lookback_retouch)))
        mark_px = float(mark) if mark is not None and float(mark) > 0 else 0.0
        if mark_px <= 0 and retouch_candles:
            mark_px = float((retouch_candles[-1] or {}).get("close") or 0)
        in_human_zone = False
        if human_mode and level_px > 0 and mark_px > 0:
            band = level_px * max(0.002, float(human_zone_pct) / 100.0)
            in_human_zone = abs(mark_px - level_px) <= band
            # Align retouch band with human zone; keep a few minutes of lookback
            touch_pct = max(touch_pct, max(0.002, float(human_zone_pct) / 100.0))
            lb = max(lb, min(8, max(3, int(lookback_retouch))))

        hit = None
        # Human path: do NOT tip-chase a retouch while mark is still extended.
        # Wait until price is in the HH/LL zone, then take a fresh strong 1m.
        if human_mode and not in_human_zone:
            notes = list(snap.notes)
            if "waiting_human_zone" not in notes:
                notes.append("waiting_human_zone")
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH" if snap.break_time else snap.state,
                reason="waiting_pullback_to_level",
                rejects=("waiting_pullback_to_level", "need_human_zone"),
                notes=tuple(notes),
                confirm_time=None,
                confirm_tf=retouch_tf,
                score=0.0,
            )
        if human_mode and in_human_zone:
            hit = find_strong_candle(
                retouch_candles,
                side=side,
                after_ts=after,
                min_body_frac=r_frac,
                lookback=lb,
            )
            if hit is not None:
                hit = {**hit, "path": "human_in_zone", "touch_time": hit["time"]}
        if hit is None and not human_mode:
            hit = find_retouch_strong(
                retouch_candles,
                side=side,
                after_ts=after,
                zone_low=float(snap.zone_low),
                zone_high=float(snap.zone_high),
                min_body_frac=r_frac,
                lookback=lb,
                level_px=level_px or None,
                atr=float(snap.atr) if snap.atr else None,
                touch_pct=touch_pct,
                closed_only=False,  # place inside the same 1m candle
                max_place_pct=place_pct,
            )
        if hit is None and human_mode and in_human_zone:
            # In zone but no strong 1m yet — keep seeking (don't expire the setup)
            notes = list(snap.notes)
            if "need_1m_in_zone" not in notes:
                notes.append("need_1m_in_zone")
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH" if snap.break_time else snap.state,
                reason="waiting_1m_strong",
                rejects=("waiting_1m_strong_candle", "human_in_zone"),
                notes=tuple(notes),
                confirm_time=None,
                confirm_tf=retouch_tf,
                score=0.0,
            )
        if hit is None:
            if snap.break_time and "need_1m_retouch" not in snap.notes:
                return replace(
                    snap,
                    notes=tuple([*snap.notes, "need_1m_retouch"]),
                    confirm_tf=retouch_tf,
                )
            return replace(snap, confirm_tf=retouch_tf)

        age = now - float(hit["time"])
        if age > max_age:
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH",
                reason="signal_1m_expired",
                rejects=("signal_1m_expired", "retouch_confirm_stale"),
                notes=tuple(
                    [*snap.notes, "need_fresh_1m_retouch", f"retouch_age_sec={int(age)}"]
                ),
                confirm_tf=retouch_tf,
            )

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
                "price": level_px or hit["close"],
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
        confirm_t = int(hit["time"])
        break_t = int(snap.break_time or after or confirm_t)
        place_sid = f"{side}:vbr_break:{break_t}:1m:{confirm_t}"
        ok_reason = (
            "vbr_1m_human_zone"
            if hit.get("path") == "human_in_zone"
            else "vbr_1m_retouch"
        )
        return replace(
            snap,
            ok=True,
            state="ENTRY_SIGNAL",
            reason=ok_reason,
            rejects=(),
            notes=tuple(
                [
                    *snap.notes,
                    "break_ok",
                    "1m_retouch" if hit.get("path") != "human_in_zone" else "human_in_zone_1m",
                    "1m_confirm_signal",
                    "fresh_retouch",
                    "signal_1m_ok",
                    "signal_1m_only",
                    "place_same_1m_candle",
                    "one_place_per_1m",
                    f"vol={float(snap.break_volume_ratio or 0):.2f}",
                ]
            ),
            score=round(min(96.0, score), 1),
            retest_time=int(hit.get("touch_time") or confirm_t),
            confirm_time=confirm_t,
            confirm_tf=retouch_tf,
            signal_id=place_sid,
            markers=markers,
        )

    return snap
