"""Dynamic exit manager: breakeven @ 1R, then ATR/Chandelier trail when strong.

Ratchet-only (never widen SL against the position). No profitability promise.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

from futures_ai_bot.analysis.breakout_retest import atr_wilder

Side = Literal["BUY", "SELL"]
TrailStatus = Literal["OPEN", "BE+", "TRAILING", "HOLD"]


@dataclass(frozen=True)
class TrailPlan:
    ok: bool
    status: TrailStatus
    side: Side
    entry: float
    sl: float
    tp: float | None
    initial_sl: float
    risk: float
    r_multiple_now: float
    strong: bool
    amend_sl: bool
    amend_tp: bool
    new_sl: float | None = None
    new_tp: float | None = None
    reason: str = ""
    notes: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _r_now(*, side: Side, entry: float, mark: float, risk: float) -> float:
    if risk <= 0 or entry <= 0:
        return 0.0
    if side == "BUY":
        return (mark - entry) / risk
    return (entry - mark) / risk


def _is_strong(
    *,
    side: Side,
    entry: float,
    mark: float,
    atr: float | None,
    stretch_atr: float = 1.25,
    candles: list[dict[str, Any]] | None = None,
    ema_len: int = 20,
) -> bool:
    """Strong = favorable ATR stretch AND (optional) mark beyond EMA."""
    if atr is None or atr <= 0 or entry <= 0:
        return False
    move = (mark - entry) if side == "BUY" else (entry - mark)
    if move < stretch_atr * atr:
        return False
    if not candles or len(candles) < ema_len + 2:
        return True
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    closes = [float(c.get("close") or 0) for c in closed if float(c.get("close") or 0) > 0]
    if len(closes) < ema_len:
        return True
    from futures_ai_bot.analysis.breakout_retest import ema_last

    ema = ema_last(closes, ema_len)
    if ema is None:
        return True
    if side == "BUY":
        return mark >= ema
    return mark <= ema


def chandelier_stop(
    *,
    side: Side,
    candles: list[dict[str, Any]],
    atr: float,
    atr_mult: float = 2.75,
    since_entry_time: int | None = None,
) -> float | None:
    """Highest high − k·ATR (long) / lowest low + k·ATR (short) since entry."""
    if atr <= 0 or not candles:
        return None
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    window: list[dict[str, Any]] = []
    for c in closed:
        t = int(c.get("open_time") or 0)
        if t > 10_000_000_000:
            t //= 1000
        if since_entry_time is not None and t < int(since_entry_time):
            continue
        window.append(c)
    if len(window) < 2:
        window = closed[-12:] if len(closed) >= 2 else closed
    if not window:
        return None
    if side == "BUY":
        hh = max(float(c.get("high") or 0) for c in window)
        return hh - atr_mult * atr if hh > 0 else None
    ll = min(float(c.get("low") or 0) for c in window)
    return ll + atr_mult * atr if ll > 0 else None


def plan_trail_exit(
    *,
    side: Side,
    entry: float,
    mark: float,
    sl: float,
    tp: float | None,
    initial_sl: float | None = None,
    candles: list[dict[str, Any]] | None = None,
    opened_at: float | None = None,
    be_at_r: float = 1.0,
    be_buffer_r: float = 0.05,
    stretch_atr: float = 1.25,
    atr_mult: float = 2.75,
    atr_length: int = 14,
    min_sl_move_pct: float = 0.05,
    extend_tp: bool = True,
    rr_tp: float = 1.5,
) -> TrailPlan:
    """Compute whether to move SL (and optionally TP). Never widens risk."""
    side_u: Side = "BUY" if side.upper() == "BUY" else "SELL"
    entry = float(entry)
    mark = float(mark)
    sl = float(sl)
    init = float(initial_sl if initial_sl is not None else sl)
    if side_u == "BUY":
        risk = entry - init
    else:
        risk = init - entry
    if risk <= 0 or entry <= 0 or mark <= 0:
        return TrailPlan(
            ok=False,
            status="HOLD",
            side=side_u,
            entry=entry,
            sl=sl,
            tp=tp,
            initial_sl=init,
            risk=0.0,
            r_multiple_now=0.0,
            strong=False,
            amend_sl=False,
            amend_tp=False,
            reason="invalid_geometry",
        )

    atr = atr_wilder(candles or [], atr_length) if candles else None
    r_now = _r_now(side=side_u, entry=entry, mark=mark, risk=risk)
    strong = _is_strong(
        side=side_u,
        entry=entry,
        mark=mark,
        atr=atr,
        stretch_atr=stretch_atr,
        candles=candles,
    )
    notes: list[str] = [f"R={r_now:.2f}"]
    if atr is not None:
        notes.append(f"atr={atr:.6g}")
    if strong:
        notes.append("strong")

    status: TrailStatus = "OPEN"
    new_sl = sl
    new_tp = tp
    amend_sl = False
    amend_tp = False
    reason = "hold"

    # 1) Breakeven after +1R
    if r_now >= be_at_r:
        status = "BE+"
        if side_u == "BUY":
            be = entry + be_buffer_r * risk
            if be > new_sl:
                new_sl = be
                amend_sl = True
                reason = "breakeven"
                notes.append("be+")
        else:
            be = entry - be_buffer_r * risk
            if be < new_sl or new_sl <= 0:
                new_sl = be
                amend_sl = True
                reason = "breakeven"
                notes.append("be+")

    # 2) Strong trail (Chandelier) — ratchet only
    if strong and atr is not None and atr > 0:
        since = int(opened_at) if opened_at else None
        trail = chandelier_stop(
            side=side_u,
            candles=candles or [],
            atr=atr,
            atr_mult=atr_mult,
            since_entry_time=since,
        )
        if trail is not None:
            if side_u == "BUY" and trail > new_sl:
                # Must stay below mark
                if trail < mark:
                    new_sl = trail
                    amend_sl = True
                    status = "TRAILING"
                    reason = "chandelier_trail"
                    notes.append("trail_up")
            if side_u == "SELL" and (new_sl <= 0 or trail < new_sl):
                if trail > mark:
                    new_sl = trail
                    amend_sl = True
                    status = "TRAILING"
                    reason = "chandelier_trail"
                    notes.append("trail_down")

    # Min move gate
    if amend_sl:
        move_pct = abs(new_sl - sl) / entry * 100.0
        if move_pct < min_sl_move_pct:
            amend_sl = False
            new_sl = sl
            notes.append("sl_move_too_small")
            if status == "TRAILING":
                status = "BE+" if r_now >= be_at_r else "OPEN"
            reason = "hold_min_move"

    # 3) Optionally extend TP to keep ≥ rr from current SL risk vs entry
    if extend_tp and amend_sl and tp is not None and rr_tp > 0:
        if side_u == "BUY":
            want_tp = entry + rr_tp * max(entry - new_sl, risk)
            if want_tp > (tp or 0) and want_tp > mark:
                new_tp = want_tp
                amend_tp = True
                notes.append("tp_extend")
        else:
            want_tp = entry - rr_tp * max(new_sl - entry, risk)
            if (tp is None or want_tp < tp) and want_tp < mark:
                new_tp = want_tp
                amend_tp = True
                notes.append("tp_extend")

    # Final guard: never instant-trigger
    if side_u == "BUY" and new_sl >= mark:
        amend_sl = False
        new_sl = sl
        reason = "sl_would_trigger"
    if side_u == "SELL" and new_sl <= mark:
        amend_sl = False
        new_sl = sl
        reason = "sl_would_trigger"

    return TrailPlan(
        ok=True,
        status=status if (amend_sl or r_now >= be_at_r or strong) else "OPEN",
        side=side_u,
        entry=entry,
        sl=sl,
        tp=tp,
        initial_sl=init,
        risk=risk,
        r_multiple_now=round(r_now, 3),
        strong=strong,
        amend_sl=amend_sl,
        amend_tp=amend_tp and new_tp is not None,
        new_sl=round(new_sl, 8) if amend_sl else None,
        new_tp=round(float(new_tp), 8) if (amend_tp and new_tp is not None) else None,
        reason=reason,
        notes=tuple(notes),
    )
