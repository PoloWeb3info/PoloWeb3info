"""VBR entry gate: strong **1m** candle for break + retouch.

1h HH/LL + vol≥1.5× arms the setup.
- Strong-break place: strong 1m continuation candle **and** close at VBR level ±0.05%
- Retouch place: zone tag + strong 1m confirmation candle **and** close at VBR level ±0.05%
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
    place_lo, place_hi = place_band(level_px=lvl, max_place_pct=max_place_pct)
    # Newest-first — old bounce must not hide a fresh 1m confirm (live signal starve bug)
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
        # Confirm on touch bar, else next closed bar (newer)
        candidates = [bar]
        if i + 1 < len(window):
            candidates.append(window[i + 1])
        # Prefer the newest strong candidate
        for cand in reversed(candidates):
            if not is_strong_candle(cand, side=side, min_body_frac=min_body_frac):
                continue
            c = float(cand.get("close") or 0)
            # Must reclaim break side inside hard place band (±0.05%)
            if side == "BUY" and c < place_lo:
                continue
            if side == "SELL" and c > place_hi:
                continue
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
) -> VbrSnapshot:
    """1m strong-candle confirm; place only when close is at VBR level ± max_place_pct."""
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
    place_pct = max(0.0005, float(max_place_pct))

    def _near_level(px: float) -> bool:
        if level_px <= 0:
            # Fall back to snap zone if level missing
            if snap.zone_low is None or snap.zone_high is None:
                return False
            return float(snap.zone_low) <= float(px) <= float(snap.zone_high)
        return in_place_band(px, level_px=level_px, max_place_pct=place_pct)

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
        # Hard: confirm close must be at VBR level ±0.05%
        if not _near_level(float(hit["close"])):
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH",
                reason="vbr_entry_zone_missed",
                rejects=("left_entry_zone", "no_chase_past_hh_ll", "need_vbr_level_price"),
                notes=tuple(
                    [
                        *snap.notes,
                        "1m_too_far_from_level",
                        "wait_retouch_at_level",
                        f"place_band_pct={place_pct * 100:.3f}",
                    ]
                ),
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
            notes=tuple(
                [
                    *snap.notes,
                    path_note,
                    "entry_gate",
                    "at_vbr_level",
                    f"place_band_pct={place_pct * 100:.3f}",
                ]
            ),
            markers=markers,
            reason=ok_reason,
        )

    # --- Armed break, waiting: try 1m retouch + strong ---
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
        r_frac = float(retouch_body_frac if retouch_body_frac is not None else 0.45)
        hit = find_retouch_strong(
            retouch_candles,
            side=side,
            after_ts=after,
            zone_low=float(snap.zone_low),
            zone_high=float(snap.zone_high),
            min_body_frac=r_frac,
            lookback=lookback_retouch,
            level_px=level_px or None,
            atr=float(snap.atr) if snap.atr else None,
            touch_pct=float(retouch_touch_pct),
            closed_only=True,
            max_place_pct=place_pct,
        )
        if hit is None:
            if snap.break_time and "need_1m_retouch" not in snap.notes:
                return replace(
                    snap,
                    notes=tuple([*snap.notes, "need_1m_retouch"]),
                    confirm_tf=retouch_tf,
                )
            return replace(snap, confirm_tf=retouch_tf)

        # Freshness: bounce confirm must be recent (15m for 1m bars)
        import time as _time

        max_age = 15 * 60
        age = float(_time.time()) - float(hit["time"])
        if age > max_age:
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH",
                reason="vbr_waiting_retest",
                rejects=("retouch_confirm_stale",),
                notes=tuple([*snap.notes, "need_fresh_1m_retouch", f"retouch_age_sec={int(age)}"]),
                confirm_tf=retouch_tf,
            )

        # Hard place band at VBR level ±0.05% (not the wide detection band)
        if not _near_level(float(hit["close"] or 0)):
            return replace(
                snap,
                ok=False,
                state="BREAK_WATCH",
                reason="vbr_entry_zone_missed",
                rejects=("retouch_too_far_from_level", "no_chase_past_hh_ll", "need_vbr_level_price"),
                notes=tuple(
                    [
                        *snap.notes,
                        "stale_or_extended_retouch",
                        "wait_near_level_bounce",
                        f"place_band_pct={place_pct * 100:.3f}",
                    ]
                ),
                confirm_tf=retouch_tf,
                late_pump=True,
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
                    "1m_confirm_entry",
                    "fresh_retouch",
                    "at_vbr_level",
                    f"place_band_pct={place_pct * 100:.3f}",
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
