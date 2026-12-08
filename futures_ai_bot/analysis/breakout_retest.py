"""Volume Breakout + Retest (VBR) — primary Futures signal path.

State machine (per symbol, closed bars only for structure TF):
  IDLE → BREAK_WATCH → RETEST_TOUCH → ENTRY_SIGNAL → (place / expire)

No profitability promise. Place only on retest hold — never chase the break candle.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Side = Literal["BUY", "SELL"]
VbrState = Literal[
    "IDLE",
    "BREAK_WATCH",
    "RETEST_TOUCH",
    "ENTRY_SIGNAL",
    "INVALID",
]


def _t_sec(raw: Any) -> int:
    t = int(raw or 0)
    if t > 10_000_000_000:
        t = t // 1000
    return t


def atr_wilder(candles: list[dict[str, Any]], length: int = 14) -> float | None:
    """Last closed-bar Wilder ATR (excludes forming bar)."""
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    if len(closed) < length + 1:
        return None
    trs: list[float] = []
    for i in range(1, len(closed)):
        h = float(closed[i].get("high") or 0)
        l = float(closed[i].get("low") or 0)
        pc = float(closed[i - 1].get("close") or 0)
        if h <= 0 or l <= 0 or pc <= 0:
            continue
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    if len(trs) < length:
        return None
    atr = sum(trs[:length]) / float(length)
    for tr in trs[length:]:
        atr = (atr * (length - 1) + tr) / float(length)
    return float(atr) if atr > 0 else None


def ema_last(closes: list[float], length: int) -> float | None:
    if length < 1 or len(closes) < length:
        return None
    k = 2.0 / (length + 1)
    ema = sum(closes[:length]) / float(length)
    for px in closes[length:]:
        ema = px * k + ema * (1 - k)
    return float(ema)


def _pivot_highs_lows(
    candles: list[dict[str, Any]], *, n: int = 3
) -> tuple[list[tuple[int, float]], list[tuple[int, float]]]:
    """Confirmed pivots on closed bars only (index into ``closed``)."""
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    highs: list[tuple[int, float]] = []
    lows: list[tuple[int, float]] = []
    if len(closed) < 2 * n + 1:
        return highs, lows
    last_i = len(closed) - n
    for i in range(n, last_i):
        h = float(closed[i].get("high") or 0)
        l = float(closed[i].get("low") or 0)
        left = closed[i - n : i]
        right = closed[i + 1 : i + n + 1]
        is_hi = all(h > float(x.get("high") or 0) for x in left) and all(
            h > float(x.get("high") or 0) for x in right
        )
        is_lo = all(l < float(x.get("low") or 0) for x in left) and all(
            l < float(x.get("low") or 0) for x in right
        )
        if is_hi and not is_lo:
            highs.append((i, h))
        elif is_lo and not is_hi:
            lows.append((i, l))
    return highs, lows


def _pivot_prominence(
    closed: list[dict[str, Any]],
    index: int,
    *,
    kind: Literal["resistance", "support"],
    pivot_n: int,
) -> float:
    """How far the pivot sticks out vs nearby bars (clean swing vs mid-chop)."""
    n = max(2, int(pivot_n))
    lo = max(0, index - n * 2)
    hi = min(len(closed), index + n * 2 + 1)
    window = closed[lo:hi]
    if not window:
        return 0.0
    px = float(closed[index].get("high" if kind == "resistance" else "low") or 0)
    if kind == "resistance":
        base = min(float(c.get("low") or 0) for c in window)
        return max(0.0, px - base)
    base = max(float(c.get("high") or 0) for c in window)
    return max(0.0, base - px)


def _select_clean_pivot(
    closed: list[dict[str, Any]],
    pivots: list[tuple[int, float]],
    *,
    kind: Literal["resistance", "support"],
    pivot_n: int,
    lookback: int,
    atr: float | None = None,
    min_swing_atr: float = 1.0,
    mode: str = "extreme",
) -> tuple[int, float] | None:
    """Pick a clean structural pivot — prefer extreme swing, not newest mid-trend tick."""
    if not pivots:
        return None
    start = max(0, len(closed) - lookback)
    recent = [(i, p) for i, p in pivots if i >= start]
    if not recent:
        return None

    scored: list[tuple[int, float, float]] = []
    need = max(0.0, float(min_swing_atr)) * float(atr or 0.0)
    for i, price in recent:
        prom = _pivot_prominence(closed, i, kind=kind, pivot_n=pivot_n)
        if atr and atr > 0 and need > 0 and prom + 1e-12 < need:
            continue
        scored.append((i, float(price), prom))

    # If ATR filter wiped everything, keep the strongest prominence pivots (still not "latest only")
    if not scored:
        for i, price in recent:
            prom = _pivot_prominence(closed, i, kind=kind, pivot_n=pivot_n)
            scored.append((i, float(price), prom))

    mode_l = str(mode or "extreme").lower()
    if mode_l == "latest":
        # legacy: newest pivot that passed filter
        i, price, _ = max(scored, key=lambda x: x[0])
        return i, price

    # extreme (default): resistance = highest clean swing; support = lowest
    if kind == "resistance":
        # highest price, then higher prominence, then newer
        i, price, _ = max(scored, key=lambda x: (x[1], x[2], x[0]))
    else:
        i, price, _ = min(scored, key=lambda x: (x[1], -x[2], -x[0]))
    return i, price


def find_resistance_level(
    candles: list[dict[str, Any]],
    *,
    pivot_n: int = 5,
    lookback: int = 40,
    atr: float | None = None,
    min_swing_atr: float = 1.0,
    mode: str = "extreme",
) -> dict[str, Any] | None:
    """Clean swing high in lookback as resistance (extreme + ATR prominence)."""
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    highs, _ = _pivot_highs_lows(candles, n=pivot_n)
    picked = _select_clean_pivot(
        closed,
        highs,
        kind="resistance",
        pivot_n=pivot_n,
        lookback=lookback,
        atr=atr,
        min_swing_atr=min_swing_atr,
        mode=mode,
    )
    if picked is None:
        return None
    i, price = picked
    return {
        "kind": "resistance",
        "price": float(price),
        "index": int(i),
        "time": _t_sec(closed[i].get("open_time")),
        "mode": str(mode or "extreme"),
    }


def find_support_level(
    candles: list[dict[str, Any]],
    *,
    pivot_n: int = 5,
    lookback: int = 40,
    atr: float | None = None,
    min_swing_atr: float = 1.0,
    mode: str = "extreme",
) -> dict[str, Any] | None:
    """Clean swing low in lookback as support (extreme + ATR prominence)."""
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    _, lows = _pivot_highs_lows(candles, n=pivot_n)
    picked = _select_clean_pivot(
        closed,
        lows,
        kind="support",
        pivot_n=pivot_n,
        lookback=lookback,
        atr=atr,
        min_swing_atr=min_swing_atr,
        mode=mode,
    )
    if picked is None:
        return None
    i, price = picked
    return {
        "kind": "support",
        "price": float(price),
        "index": int(i),
        "time": _t_sec(closed[i].get("open_time")),
        "mode": str(mode or "extreme"),
    }


@dataclass
class VbrSnapshot:
    ok: bool
    state: VbrState
    side: Side | None
    reason: str
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    score: float = 0.0
    signal_id: str | None = None
    level: dict[str, Any] | None = None
    zone_low: float | None = None
    zone_high: float | None = None
    break_time: int | None = None
    break_index: int | None = None
    break_volume_ratio: float | None = None
    retest_time: int | None = None
    retest_index: int | None = None
    confirm_time: int | None = None
    atr: float | None = None
    htf_ok: bool | None = None
    late_pump: bool = False
    sl: float | None = None
    tp: float | None = None
    r_multiple: float | None = None
    risk_pct: float | None = None
    structure_tf: str = "15m"
    confirm_tf: str = "5m"
    htf_tf: str = "1h"
    chart_lines: dict[str, list[dict[str, float | int]]] = field(default_factory=dict)
    markers: list[dict[str, Any]] = field(default_factory=list)
    honesty: str = (
        "VBR: volume break (+ optional strong-break entry) or retest hold — not a profitability promise."
    )

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def vbr_signal_id(snap: VbrSnapshot) -> str | None:
    if snap.side not in {"BUY", "SELL"} or snap.break_time is None:
        return None
    return f"{snap.side}:vbr_break:{int(snap.break_time)}"


def _volume_ratio(candles: list[dict[str, Any]], idx: int, lookback: int = 20) -> float:
    if idx <= 0:
        return 0.0
    start = max(0, idx - lookback)
    vols = [float(candles[i].get("volume") or 0) for i in range(start, idx)]
    vols = [v for v in vols if v > 0]
    if not vols:
        return 0.0
    avg = sum(vols) / len(vols)
    cur = float(candles[idx].get("volume") or 0)
    return (cur / avg) if avg > 0 else 0.0


def _htf_allows(side: Side, htf_candles: list[dict[str, Any]] | None, ema_len: int = 20) -> bool:
    if not htf_candles or len(htf_candles) < ema_len + 2:
        return True  # soft: missing HTF does not block
    closed = htf_candles[:-1] if len(htf_candles) > 1 else list(htf_candles)
    closes = [float(c.get("close") or 0) for c in closed if float(c.get("close") or 0) > 0]
    if len(closes) < ema_len:
        return True
    ema = ema_last(closes, ema_len)
    last = closes[-1]
    if ema is None or last <= 0:
        return True
    if side == "BUY":
        return last >= ema
    return last <= ema


def _chart_level_lines(
    *,
    level: float,
    zone_low: float,
    zone_high: float,
    candles: list[dict[str, Any]],
    from_index: int,
) -> dict[str, list[dict[str, float | int]]]:
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    if not closed:
        return {"level": [], "zone_high": [], "zone_low": []}
    i0 = max(0, min(from_index, len(closed) - 1))
    t0 = _t_sec(closed[i0].get("open_time"))
    t1 = _t_sec(closed[-1].get("open_time"))
    if t1 <= t0:
        step = 900
        t1 = t0 + step
    return {
        "level": [{"time": t0, "value": level}, {"time": t1, "value": level}],
        "zone_high": [{"time": t0, "value": zone_high}, {"time": t1, "value": zone_high}],
        "zone_low": [{"time": t0, "value": zone_low}, {"time": t1, "value": zone_low}],
    }


def compute_breakout_retest(
    structure_candles: list[dict[str, Any]],
    confirm_candles: list[dict[str, Any]] | None = None,
    htf_candles: list[dict[str, Any]] | None = None,
    *,
    structure_tf: str = "15m",
    confirm_tf: str = "5m",
    htf_tf: str = "1h",
    pivot_n: int = 5,
    level_lookback: int = 40,
    vol_mult: float = 1.5,
    zone_atr_k: float = 0.2,
    max_wait_bars: int = 12,
    late_pump_atr: float = 1.0,
    min_break_atr: float = 0.1,
    min_swing_atr: float = 1.0,
    level_mode: str = "extreme",
    allow_break_entry: bool = True,
    allow_retest_entry: bool = False,  # retouch/retest place off — strong-break only
    break_entry_max_age_bars: int = 0,  # 0 = only forming break candle (no next-bar signal)
    break_sl_atr: float = 0.15,
    entry_zone_atr: float = 0.45,  # place only inside level ± this; outside = miss
    max_risk_atr: float = 0.75,
    max_risk_pct: float | None = None,  # e.g. $0.55 / $30 notional ≈ 1.83%
    rr_tp: float = 1.5,
    atr_length: int = 14,
    require_htf: bool = True,
) -> VbrSnapshot:
    """Evaluate VBR on structure TF (default 15m) with optional 5m confirm + 1h filter."""
    base_notes: list[str] = []
    closed = structure_candles[:-1] if len(structure_candles) > 1 else list(structure_candles)
    if len(closed) < max(25, pivot_n * 2 + 5):
        return VbrSnapshot(
            ok=False,
            state="IDLE",
            side=None,
            reason="vbr_warming",
            rejects=("need_more_candles",),
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
        )

    atr = atr_wilder(structure_candles, atr_length)
    if atr is None or atr <= 0:
        return VbrSnapshot(
            ok=False,
            state="IDLE",
            side=None,
            reason="vbr_atr_not_ready",
            rejects=("atr_not_ready",),
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
        )

    resistance = find_resistance_level(
        structure_candles,
        pivot_n=pivot_n,
        lookback=level_lookback,
        atr=atr,
        min_swing_atr=min_swing_atr,
        mode=level_mode,
    )
    support = find_support_level(
        structure_candles,
        pivot_n=pivot_n,
        lookback=level_lookback,
        atr=atr,
        min_swing_atr=min_swing_atr,
        mode=level_mode,
    )

    # Strong-break: only while the *forming* candle is the break candle (same bar).
    # Next candle after close → no ENTRY from this path (CHoCH gated upstream).
    if allow_break_entry and len(structure_candles) >= 2:
        form_i = len(structure_candles) - 1
        form_buy = _bar_break_at(
            structure_candles,
            form_i,
            side="BUY",
            level=resistance,
            atr=atr,
            vol_mult=vol_mult,
            min_break_atr=min_break_atr,
        )
        form_sell = _bar_break_at(
            structure_candles,
            form_i,
            side="SELL",
            level=support,
            atr=atr,
            vol_mult=vol_mult,
            min_break_atr=min_break_atr,
        )
        forming_hits = [c for c in (form_buy, form_sell) if c is not None]
        if forming_hits:
            fb = max(forming_hits, key=lambda x: float(x["volume_ratio"]))
            htf_ok_f = _htf_allows(fb["side"], htf_candles) if require_htf else True
            if htf_ok_f:
                return _strong_break_snapshot(
                    fb,
                    structure_candles=structure_candles,
                    atr=atr,
                    zone_atr_k=zone_atr_k,
                    break_sl_atr=break_sl_atr,
                    entry_zone_atr=entry_zone_atr,
                    max_risk_atr=max_risk_atr,
                    max_risk_pct=max_risk_pct,
                    rr_tp=rr_tp,
                    structure_tf=structure_tf,
                    confirm_tf=confirm_tf,
                    htf_tf=htf_tf,
                    htf_ok=True,
                )

    # Scan newest closed bars for a fresh break within max_wait_bars window end
    buy_break = _scan_break(
        closed,
        side="BUY",
        level=resistance,
        atr=atr,
        vol_mult=vol_mult,
        min_break_atr=min_break_atr,
        max_age_bars=max_wait_bars + 2,
    )
    sell_break = _scan_break(
        closed,
        side="SELL",
        level=support,
        atr=atr,
        vol_mult=vol_mult,
        min_break_atr=min_break_atr,
        max_age_bars=max_wait_bars + 2,
    )

    # Prefer the more recent break
    candidates = [c for c in (buy_break, sell_break) if c is not None]
    if not candidates:
        # Idle with nearest level drawn for chart visibility
        level = resistance or support
        lines: dict[str, list[dict[str, float | int]]] = {}
        markers: list[dict[str, Any]] = []
        zone_low = zone_high = None
        if level:
            zpad = zone_atr_k * atr
            zone_low = float(level["price"]) - zpad
            zone_high = float(level["price"]) + zpad
            lines = _chart_level_lines(
                level=float(level["price"]),
                zone_low=zone_low,
                zone_high=zone_high,
                candles=structure_candles,
                from_index=int(level["index"]),
            )
            markers.append(
                {
                    "time": int(level["time"]),
                    "position": "aboveBar" if level["kind"] == "resistance" else "belowBar",
                    "color": "#e6c07b",
                    "shape": "circle",
                    "text": "LVL",
                }
            )
        return VbrSnapshot(
            ok=False,
            state="IDLE",
            side=None,
            reason="vbr_waiting_break",
            rejects=("no_volume_breakout",),
            notes=tuple(base_notes),
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            atr=atr,
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    br = max(candidates, key=lambda x: int(x["index"]))
    side: Side = br["side"]  # type: ignore[assignment]
    level = br["level"]
    break_i = int(br["index"])
    break_t = int(br["time"])
    vol_r = float(br["volume_ratio"])
    level_px = float(level["price"])
    zpad = zone_atr_k * atr
    zone_low = level_px - zpad
    zone_high = level_px + zpad
    age = (len(closed) - 1) - break_i
    lines = _chart_level_lines(
        level=level_px,
        zone_low=zone_low,
        zone_high=zone_high,
        candles=structure_candles,
        from_index=int(level["index"]),
    )
    markers = [
        {
            "time": int(level["time"]),
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#e6c07b",
            "shape": "circle",
            "text": "LVL",
        },
        {
            "time": break_t,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "BREAK",
        },
    ]

    htf_ok = _htf_allows(side, htf_candles) if require_htf else True
    if require_htf and not htf_ok:
        return VbrSnapshot(
            ok=False,
            state="BREAK_WATCH",
            side=side,
            reason="vbr_htf_against",
            rejects=["htf_against", f"htf={htf_tf}"],
            notes=("break_ok", f"vol={vol_r:.2f}"),
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=False,
            signal_id=f"{side}:vbr_break:{break_t}",
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    if age > max_wait_bars:
        return VbrSnapshot(
            ok=False,
            state="INVALID",
            side=side,
            reason="vbr_retest_timeout",
            rejects=["retest_timeout", f"age_bars={age}"],
            notes=("break_ok", f"vol={vol_r:.2f}"),
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            signal_id=f"{side}:vbr_break:{break_t}",
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    # Failed break: close back through level after break
    for j in range(break_i + 1, len(closed)):
        c = float(closed[j].get("close") or 0)
        if side == "BUY" and c < zone_low:
            return VbrSnapshot(
                ok=False,
                state="INVALID",
                side=side,
                reason="vbr_retest_failed",
                rejects=["retest_failed_close_under"],
                level=level,
                zone_low=zone_low,
                zone_high=zone_high,
                break_time=break_t,
                break_index=break_i,
                break_volume_ratio=round(vol_r, 3),
                atr=atr,
                htf_ok=htf_ok,
                signal_id=f"{side}:vbr_break:{break_t}",
                structure_tf=structure_tf,
                confirm_tf=confirm_tf,
                htf_tf=htf_tf,
                chart_lines=lines,
                markers=markers,
            )
        if side == "SELL" and c > zone_high:
            return VbrSnapshot(
                ok=False,
                state="INVALID",
                side=side,
                reason="vbr_retest_failed",
                rejects=["retest_failed_close_over"],
                level=level,
                zone_low=zone_low,
                zone_high=zone_high,
                break_time=break_t,
                break_index=break_i,
                break_volume_ratio=round(vol_r, 3),
                atr=atr,
                htf_ok=htf_ok,
                signal_id=f"{side}:vbr_break:{break_t}",
                structure_tf=structure_tf,
                confirm_tf=confirm_tf,
                htf_tf=htf_tf,
                chart_lines=lines,
                markers=markers,
            )

    # Forming bar already reclaimed zone → setup invalid (don't keep ENTRY alive)
    forming_early = structure_candles[-1] if structure_candles else None
    if forming_early is not None:
        fc = float(forming_early.get("close") or 0)
        fh = float(forming_early.get("high") or 0)
        fl = float(forming_early.get("low") or 0)
        if side == "BUY" and (fc < zone_low or fl < zone_low - 0.1 * atr):
            return VbrSnapshot(
                ok=False,
                state="INVALID",
                side=side,
                reason="vbr_setup_invalidated",
                rejects=["zone_reclaimed_after_signal", "no_new_retest"],
                level=level,
                zone_low=zone_low,
                zone_high=zone_high,
                break_time=break_t,
                break_index=break_i,
                break_volume_ratio=round(vol_r, 3),
                atr=atr,
                htf_ok=htf_ok,
                signal_id=f"{side}:vbr_break:{break_t}",
                structure_tf=structure_tf,
                confirm_tf=confirm_tf,
                htf_tf=htf_tf,
                chart_lines=lines,
                markers=markers,
            )
        if side == "SELL" and (fc > zone_high or fh > zone_high + 0.1 * atr):
            return VbrSnapshot(
                ok=False,
                state="INVALID",
                side=side,
                reason="vbr_setup_invalidated",
                rejects=["zone_reclaimed_after_signal", "no_new_retest"],
                level=level,
                zone_low=zone_low,
                zone_high=zone_high,
                break_time=break_t,
                break_index=break_i,
                break_volume_ratio=round(vol_r, 3),
                atr=atr,
                htf_ok=htf_ok,
                signal_id=f"{side}:vbr_break:{break_t}",
                structure_tf=structure_tf,
                confirm_tf=confirm_tf,
                htf_tf=htf_tf,
                chart_lines=lines,
                markers=markers,
            )

    # Retouch/retest place disabled — only forming strong-break can ENTRY
    if not allow_retest_entry:
        return VbrSnapshot(
            ok=False,
            state="BREAK_WATCH",
            side=side,
            reason="vbr_retest_disabled",
            rejects=["retest_entry_off", "strong_break_only"],
            notes=("break_ok", "retest_disabled", f"vol={vol_r:.2f}", f"age_bars={age}"),
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            signal_id=f"{side}:vbr_break:{break_t}",
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    # Retest touch on structure TF after break
    touch_i: int | None = None
    for j in range(break_i + 1, len(closed)):
        lo = float(closed[j].get("low") or 0)
        hi = float(closed[j].get("high") or 0)
        if side == "BUY" and lo <= zone_high and lo >= zone_low - atr * 0.05:
            touch_i = j
            break
        if side == "SELL" and hi >= zone_low and hi <= zone_high + atr * 0.05:
            touch_i = j
            break

    if touch_i is None:
        # Strong-break ENTRY is forming-candle only (handled above). Closed break → wait retest.
        return VbrSnapshot(
            ok=False,
            state="BREAK_WATCH",
            side=side,
            reason="vbr_waiting_retest",
            rejects=["waiting_retest"],
            notes=("break_ok", f"vol={vol_r:.2f}", f"age_bars={age}"),
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            signal_id=f"{side}:vbr_break:{break_t}",
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    touch_t = _t_sec(closed[touch_i].get("open_time"))
    markers.append(
        {
            "time": touch_t,
            "position": "belowBar" if side == "BUY" else "aboveBar",
            "color": "#61afef",
            "shape": "circle",
            "text": "RETEST",
        }
    )

    # Hold confirm: prefer 5m after touch time; else structure bar close hold
    hold_ok, confirm_t, confirm_note = _confirm_hold(
        side=side,
        zone_low=zone_low,
        zone_high=zone_high,
        structure_closed=closed,
        touch_i=touch_i,
        confirm_candles=confirm_candles,
        touch_time=touch_t,
    )
    if not hold_ok:
        return VbrSnapshot(
            ok=False,
            state="RETEST_TOUCH",
            side=side,
            reason="vbr_waiting_hold",
            rejects=["waiting_hold_confirm"],
            notes=("break_ok", "retest_touched", confirm_note),
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            retest_time=touch_t,
            retest_index=touch_i,
            atr=atr,
            htf_ok=htf_ok,
            signal_id=f"{side}:vbr_break:{break_t}",
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    # Live invalidate: forming bar reclaims through zone (no fresh retest — setup dead)
    forming = structure_candles[-1] if structure_candles else None
    if forming is not None and zone_low is not None and zone_high is not None:
        f_close = float(forming.get("close") or 0)
        f_high = float(forming.get("high") or 0)
        f_low = float(forming.get("low") or 0)
        reclaim = False
        if side == "SELL" and (
            f_close > float(zone_high) or f_high > float(zone_high) + 0.1 * atr
        ):
            reclaim = True
        if side == "BUY" and (
            f_close < float(zone_low) or f_low < float(zone_low) - 0.1 * atr
        ):
            reclaim = True
        if reclaim:
            return VbrSnapshot(
                ok=False,
                state="INVALID",
                side=side,
                reason="vbr_setup_invalidated",
                rejects=["zone_reclaimed_after_signal", "no_new_retest"],
                notes=("break_ok", "retest_hold_was_ok", "price_ran_through_zone"),
                level=level,
                zone_low=zone_low,
                zone_high=zone_high,
                break_time=break_t,
                break_index=break_i,
                break_volume_ratio=round(vol_r, 3),
                retest_time=touch_t,
                retest_index=touch_i,
                confirm_time=confirm_t,
                atr=atr,
                htf_ok=htf_ok,
                signal_id=f"{side}:vbr_break:{break_t}",
                structure_tf=structure_tf,
                confirm_tf=confirm_tf,
                htf_tf=htf_tf,
                chart_lines=lines,
                markers=markers,
            )

    # Late pump: mark too far beyond level (chase)
    mark = float(closed[-1].get("close") or 0)
    if forming is not None:
        mark = float(forming.get("close") or mark)
    late = False
    if side == "BUY" and mark > level_px + late_pump_atr * atr:
        late = True
    if side == "SELL" and mark < level_px - late_pump_atr * atr:
        late = True
    if late:
        return VbrSnapshot(
            ok=False,
            state="RETEST_TOUCH",
            side=side,
            reason="vbr_late_pump",
            rejects=["late_pump_reject"],
            notes=("hold_ok", confirm_note),
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            retest_time=touch_t,
            retest_index=touch_i,
            confirm_time=confirm_t,
            atr=atr,
            htf_ok=htf_ok,
            late_pump=True,
            signal_id=f"{side}:vbr_break:{break_t}",
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    # Structure SL / TP — level-ish swing, then ATR risk cap so TP stays tight
    swing = _retest_swing(closed, touch_i=touch_i, side=side, atr=atr)
    if side == "BUY":
        raw_sl = min(float(swing), float(zone_low)) - 0.05 * atr
    else:
        raw_sl = max(float(swing), float(zone_high)) + 0.05 * atr
    sl, tp, risk = _tight_sl_tp(
        side=side,
        mark=mark,
        raw_sl=raw_sl,
        atr=atr,
        rr_tp=rr_tp,
        max_risk_atr=max_risk_atr,
        max_risk_pct=max_risk_pct,
    )
    if risk <= 0 or tp is None:
        return VbrSnapshot(
            ok=False,
            state="RETEST_TOUCH",
            side=side,
            reason="vbr_sl_invalid",
            rejects=["sl_invalid"],
            level=level,
            zone_low=zone_low,
            zone_high=zone_high,
            break_time=break_t,
            atr=atr,
            signal_id=f"{side}:vbr_break:{break_t}",
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )

    risk_pct = (risk / mark) * 100.0 if mark > 0 else None
    score = 82.0
    if vol_r >= 2.0:
        score += 4.0
    if htf_ok:
        score += 4.0
    if confirm_note.startswith("5m"):
        score += 2.0
    score = min(98.0, score)

    markers.append(
        {
            "time": int(confirm_t or touch_t),
            "position": "belowBar" if side == "BUY" else "aboveBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "ENTRY",
        }
    )

    return VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side=side,
        reason="vbr_retest_hold",
        rejects=(),
        notes=("break_ok", "retest_hold", confirm_note, f"vol={vol_r:.2f}"),
        score=round(score, 1),
        signal_id=f"{side}:vbr_break:{break_t}",
        level=level,
        zone_low=zone_low,
        zone_high=zone_high,
        break_time=break_t,
        break_index=break_i,
        break_volume_ratio=round(vol_r, 3),
        retest_time=touch_t,
        retest_index=touch_i,
        confirm_time=confirm_t,
        atr=atr,
        htf_ok=htf_ok,
        late_pump=False,
        sl=round(sl, 8),
        tp=round(tp, 8),
        r_multiple=float(rr_tp),
        risk_pct=round(risk_pct, 3) if risk_pct is not None else None,
        structure_tf=structure_tf,
        confirm_tf=confirm_tf,
        htf_tf=htf_tf,
        chart_lines=lines,
        markers=markers,
    )


def _bar_break_at(
    candles: list[dict[str, Any]],
    i: int,
    *,
    side: Side,
    level: dict[str, Any] | None,
    atr: float,
    vol_mult: float,
    min_break_atr: float,
) -> dict[str, Any] | None:
    """True volume break on candle ``i`` (fresh vs prior close)."""
    if not level or i <= 0 or i >= len(candles):
        return None
    level_px = float(level["price"])
    level_i = int(level["index"])
    if i <= level_i:
        return None
    prev_c = float(candles[i - 1].get("close") or 0)
    if side == "BUY" and prev_c > level_px:
        return None
    if side == "SELL" and prev_c < level_px:
        return None
    c = float(candles[i].get("close") or 0)
    if side == "BUY":
        if c <= level_px or (c - level_px) < min_break_atr * atr:
            return None
    else:
        if c >= level_px or (level_px - c) < min_break_atr * atr:
            return None
    vr = _volume_ratio(candles, i, 20)
    if vr < vol_mult:
        return None
    return {
        "side": side,
        "level": level,
        "index": i,
        "time": _t_sec(candles[i].get("open_time")),
        "volume_ratio": vr,
    }


def _tight_sl_tp(
    *,
    side: Side,
    mark: float,
    raw_sl: float,
    atr: float,
    rr_tp: float,
    max_risk_atr: float = 0.75,
    max_risk_pct: float | None = None,
    min_risk_atr: float = 0.12,
) -> tuple[float, float | None, float]:
    """Cap SL by ATR and optional % of price (from target $ risk / notional)."""
    if mark <= 0 or atr <= 0:
        return raw_sl, None, 0.0
    max_risk = max(0.2, float(max_risk_atr)) * atr
    if max_risk_pct is not None and float(max_risk_pct) > 0:
        max_risk = min(max_risk, float(max_risk_pct) * mark)
    min_risk = max(0.05, float(min_risk_atr)) * atr
    # Don't force min_risk above the dollar/% cap
    if min_risk > max_risk:
        min_risk = max_risk * 0.5
    if side == "BUY":
        sl = float(raw_sl)
        risk = mark - sl
        if risk > max_risk:
            sl = mark - max_risk
            risk = max_risk
        if risk < min_risk:
            sl = mark - min_risk
            risk = min_risk
        tp = mark + float(rr_tp) * risk
    else:
        sl = float(raw_sl)
        risk = sl - mark
        if risk > max_risk:
            sl = mark + max_risk
            risk = max_risk
        if risk < min_risk:
            sl = mark + min_risk
            risk = min_risk
        tp = mark - float(rr_tp) * risk
    return sl, tp, risk


def _strong_break_snapshot(
    br: dict[str, Any],
    *,
    structure_candles: list[dict[str, Any]],
    atr: float,
    zone_atr_k: float,
    break_sl_atr: float,
    entry_zone_atr: float = 0.45,
    max_risk_atr: float = 0.75,
    max_risk_pct: float | None = None,
    rr_tp: float = 1.5,
    structure_tf: str = "1h",
    confirm_tf: str = "1h",
    htf_tf: str = "1h",
    htf_ok: bool = True,
) -> VbrSnapshot:
    side: Side = br["side"]  # type: ignore[assignment]
    level = br["level"]
    break_i = int(br["index"])
    break_t = int(br["time"])
    vol_r = float(br["volume_ratio"])
    level_px = float(level["price"])
    zpad = zone_atr_k * atr
    zone_low = level_px - zpad
    zone_high = level_px + zpad
    ez = max(0.15, float(entry_zone_atr)) * atr
    # Visual band only — strong-break places ON the break candle itself.
    # Do NOT miss when close runs >0.45 ATR past the level (normal for 1.5× vol breaks).
    if side == "BUY":
        entry_lo = level_px
        entry_hi = level_px + ez
    else:
        entry_lo = level_px - ez
        entry_hi = level_px
    bar = structure_candles[break_i]
    mark = float(bar.get("close") or 0)
    lines = _chart_level_lines(
        level=level_px,
        zone_low=entry_lo,
        zone_high=entry_hi,
        candles=structure_candles,
        from_index=int(level["index"]),
    )
    markers: list[dict[str, Any]] = [
        {
            "time": int(level["time"]),
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#e6c07b",
            "shape": "circle",
            "text": "LVL",
        },
        {
            "time": break_t,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "BREAK",
        },
    ]
    sid = f"{side}:vbr_break:{break_t}"
    if mark <= 0:
        return VbrSnapshot(
            ok=False,
            state="INVALID",
            side=side,
            reason="vbr_entry_zone_missed",
            rejects=["bad_mark"],
            notes=("break_ok", "bad_mark"),
            level=level,
            zone_low=entry_lo,
            zone_high=entry_hi,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            signal_id=sid,
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )
    # Still on break side? If wick/close already reclaimed level → no entry.
    if side == "BUY" and mark <= level_px:
        return VbrSnapshot(
            ok=False,
            state="INVALID",
            side=side,
            reason="vbr_setup_invalidated",
            rejects=["reclaimed_level_on_break_bar"],
            notes=("break_ok", "reclaimed_on_break_bar", f"vol={vol_r:.2f}"),
            level=level,
            zone_low=entry_lo,
            zone_high=entry_hi,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            signal_id=sid,
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )
    if side == "SELL" and mark >= level_px:
        return VbrSnapshot(
            ok=False,
            state="INVALID",
            side=side,
            reason="vbr_setup_invalidated",
            rejects=["reclaimed_level_on_break_bar"],
            notes=("break_ok", "reclaimed_on_break_bar", f"vol={vol_r:.2f}"),
            level=level,
            zone_low=entry_lo,
            zone_high=entry_hi,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            signal_id=sid,
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers,
        )
    pad = max(0.05, float(break_sl_atr)) * atr
    # Tight: just beyond break level (ignore deep wick / far zone low)
    if side == "BUY":
        raw_sl = level_px - pad
    else:
        raw_sl = level_px + pad
    sl, tp, risk = _tight_sl_tp(
        side=side,
        mark=mark,
        raw_sl=raw_sl,
        atr=atr,
        rr_tp=rr_tp,
        max_risk_atr=max_risk_atr,
        max_risk_pct=max_risk_pct,
    )
    markers.append(
        {
            "time": break_t,
            "position": "belowBar" if side == "BUY" else "aboveBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "ENTRY",
        }
    )
    if risk <= 0 or tp is None or mark <= 0:
        return VbrSnapshot(
            ok=False,
            state="BREAK_WATCH",
            side=side,
            reason="vbr_waiting_retest",
            rejects=["invalid_risk_on_break"],
            notes=("break_ok", "strong_break_skipped", f"vol={vol_r:.2f}"),
            level=level,
            zone_low=entry_lo,
            zone_high=entry_hi,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            signal_id=sid,
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            chart_lines=lines,
            markers=markers[:2],
        )
    risk_pct = (risk / mark) * 100.0
    score = 84.0
    if vol_r >= 2.0:
        score += 4.0
    if htf_ok:
        score += 2.0
    return VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side=side,
        reason="vbr_strong_break",
        rejects=(),
        notes=(
            "break_ok",
            "strong_break_entry",
            "same_candle_only",
            "one_signal_one_trade",
            "break_candle_entry",
            "no_entry_zone_chase_gate",
            "no_retest",
            f"vol={vol_r:.2f}",
            "age_bars=0",
            f"ext_atr={(abs(mark - level_px) / atr) if atr else 0:.2f}",
        ),
        score=round(min(96.0, score), 1),
        signal_id=sid,
        level=level,
        zone_low=entry_lo,
        zone_high=entry_hi,
        break_time=break_t,
        break_index=break_i,
        break_volume_ratio=round(vol_r, 3),
        confirm_time=break_t,
        atr=atr,
        htf_ok=htf_ok,
        late_pump=False,
        sl=round(sl, 8),
        tp=round(float(tp), 8),
        r_multiple=float(rr_tp),
        risk_pct=round(risk_pct, 3),
        structure_tf=structure_tf,
        confirm_tf=confirm_tf,
        htf_tf=htf_tf,
        chart_lines=lines,
        markers=markers,
    )


def _scan_break(
    closed: list[dict[str, Any]],
    *,
    side: Side,
    level: dict[str, Any] | None,
    atr: float,
    vol_mult: float,
    min_break_atr: float,
    max_age_bars: int,
) -> dict[str, Any] | None:
    if not level:
        return None
    level_i = int(level["index"])
    start = max(level_i + 1, len(closed) - max_age_bars - 1)
    found: dict[str, Any] | None = None
    for i in range(start, len(closed)):
        hit = _bar_break_at(
            closed,
            i,
            side=side,
            level=level,
            atr=atr,
            vol_mult=vol_mult,
            min_break_atr=min_break_atr,
        )
        if hit is not None:
            found = hit
    return found


def _confirm_hold(
    *,
    side: Side,
    zone_low: float,
    zone_high: float,
    structure_closed: list[dict[str, Any]],
    touch_i: int,
    confirm_candles: list[dict[str, Any]] | None,
    touch_time: int,
) -> tuple[bool, int | None, str]:
    # 5m confirm after touch
    if confirm_candles and len(confirm_candles) >= 3:
        conf = confirm_candles[:-1] if len(confirm_candles) > 1 else list(confirm_candles)
        for c in conf:
            t = _t_sec(c.get("open_time"))
            if t < touch_time:
                continue
            o = float(c.get("open") or 0)
            cl = float(c.get("close") or 0)
            lo = float(c.get("low") or 0)
            hi = float(c.get("high") or 0)
            if side == "BUY":
                tagged = lo <= zone_high and lo >= zone_low - (zone_high - zone_low)
                bull = cl > o and cl >= zone_low
                if tagged and bull:
                    return True, t, "5m_hold"
            else:
                tagged = hi >= zone_low and hi <= zone_high + (zone_high - zone_low)
                bear = cl < o and cl <= zone_high
                if tagged and bear:
                    return True, t, "5m_hold"

    # Structure TF hold: touch bar or next closed bar holds
    for j in range(touch_i, min(touch_i + 2, len(structure_closed))):
        c = structure_closed[j]
        o = float(c.get("open") or 0)
        cl = float(c.get("close") or 0)
        if side == "BUY" and cl >= zone_low and cl > o:
            return True, _t_sec(c.get("open_time")), "15m_hold"
        if side == "SELL" and cl <= zone_high and cl < o:
            return True, _t_sec(c.get("open_time")), "15m_hold"
    return False, None, "waiting_confirm_candle"


def _retest_swing(
    closed: list[dict[str, Any]], *, touch_i: int, side: Side, atr: float
) -> float:
    window = closed[max(0, touch_i - 2) : touch_i + 1]
    if side == "BUY":
        return min(float(c.get("low") or 0) for c in window) if window else 0.0
    return max(float(c.get("high") or 0) for c in window) if window else 0.0
