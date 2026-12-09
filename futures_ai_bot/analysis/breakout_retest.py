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


def _label_highs_lows(
    candles: list[dict[str, Any]], *, n: int = 3
) -> tuple[list[tuple[int, float, str | None]], list[tuple[int, float, str | None]]]:
    """Label swing highs/lows as HH/HL/LH/LL vs prior same-kind swing (chronological)."""
    highs, lows = _pivot_highs_lows(candles, n=n)
    events = sorted(
        [(i, float(p), "high") for i, p in highs] + [(i, float(p), "low") for i, p in lows],
        key=lambda x: x[0],
    )
    last_high: float | None = None
    last_low: float | None = None
    out_h: list[tuple[int, float, str | None]] = []
    out_l: list[tuple[int, float, str | None]] = []
    for i, price, kind in events:
        if kind == "high":
            label: str | None = None if last_high is None else ("HH" if price > last_high else "LH")
            last_high = price
            out_h.append((i, price, label))
        else:
            label = None if last_low is None else ("HL" if price > last_low else "LL")
            last_low = price
            out_l.append((i, price, label))
    return out_h, out_l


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


def _level_tag(level: dict[str, Any] | None) -> str:
    lab = str((level or {}).get("structure_label") or "").upper()
    if lab in {"HH", "HL", "LH", "LL"}:
        return lab
    return "LVL"


def _hh_ll_structure_markers(
    candles: list[dict[str, Any]],
    *,
    pivot_n: int,
    lookback: int,
) -> list[dict[str, Any]]:
    """Chart markers for the same HH/HL/LH/LL series used by the place gate."""
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    if not closed:
        return []
    start = max(0, len(closed) - lookback)
    highs, lows = _label_highs_lows(candles, n=pivot_n)
    colors = {
        "HH": "#3ecf8e",
        "LH": "#94a3b8",
        "LL": "#f07178",
        "HL": "#94a3b8",
    }
    out: list[dict[str, Any]] = []
    for i, price, lab in highs + lows:
        if lab is None or i < start or i >= len(closed):
            continue
        hi = lab in {"HH", "LH"}
        out.append(
            {
                "time": _t_sec(closed[i].get("open_time")),
                "price": float(price),
                "text": lab,
                "kind": "hh_ll",
                "structure_label": lab,
                "side": "BUY" if hi else "SELL",
                "position": "aboveBar" if hi else "belowBar",
                "color": colors.get(lab, "#e6c07b"),
                "shape": "circle",
            }
        )
    return out


def find_resistance_level(
    candles: list[dict[str, Any]],
    *,
    pivot_n: int = 5,
    lookback: int = 40,
    atr: float | None = None,
    min_swing_atr: float = 1.0,
    mode: str = "extreme",
    require_hh_ll: bool = False,
) -> dict[str, Any] | None:
    """Clean swing high in lookback as resistance (extreme + ATR prominence).

    When ``require_hh_ll`` is on, only HH-labeled highs qualify for BUY breaks.
    """
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    highs_l, _ = _label_highs_lows(candles, n=pivot_n)
    label_by_i = {i: lab for i, _p, lab in highs_l}
    pivots = [
        (i, p)
        for i, p, lab in highs_l
        if (not require_hh_ll) or lab == "HH"
    ]
    picked = _select_clean_pivot(
        closed,
        pivots,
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
        "structure_label": label_by_i.get(i),
    }


def find_support_level(
    candles: list[dict[str, Any]],
    *,
    pivot_n: int = 5,
    lookback: int = 40,
    atr: float | None = None,
    min_swing_atr: float = 1.0,
    mode: str = "extreme",
    require_hh_ll: bool = False,
) -> dict[str, Any] | None:
    """Clean swing low in lookback as support (extreme + ATR prominence).

    When ``require_hh_ll`` is on, only LL-labeled lows qualify for SELL breaks.
    """
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    _, lows_l = _label_highs_lows(candles, n=pivot_n)
    label_by_i = {i: lab for i, _p, lab in lows_l}
    pivots = [
        (i, p)
        for i, p, lab in lows_l
        if (not require_hh_ll) or lab == "LL"
    ]
    picked = _select_clean_pivot(
        closed,
        pivots,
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
        "structure_label": label_by_i.get(i),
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
    # Both-side place levels (HH resistance + LL support) always tracked together
    resistance_level: dict[str, Any] | None = None
    support_level: dict[str, Any] | None = None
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
        return {"level": [], "zone_high": [], "zone_low": [], "hh": [], "ll": []}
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
        "hh": [],
        "ll": [],
    }


def _horizontal_line(
    candles: list[dict[str, Any]], *, price: float, from_index: int
) -> list[dict[str, float | int]]:
    closed = candles[:-1] if len(candles) > 1 else list(candles)
    if not closed or price <= 0:
        return []
    i0 = max(0, min(int(from_index), len(closed) - 1))
    t0 = _t_sec(closed[i0].get("open_time"))
    t1 = _t_sec(closed[-1].get("open_time"))
    if t1 <= t0:
        t1 = t0 + 3600
    return [{"time": t0, "value": float(price)}, {"time": t1, "value": float(price)}]


def _dual_hh_ll_chart_lines(
    *,
    resistance: dict[str, Any] | None,
    support: dict[str, Any] | None,
    candles: list[dict[str, Any]],
    active: dict[str, Any] | None = None,
    zone_atr_k: float = 0.2,
    atr: float | None = None,
) -> dict[str, list[dict[str, float | int]]]:
    """Both-side VBR levels: HH (up/break buy) + LL (down/break sell)."""
    hh = (
        _horizontal_line(
            candles, price=float(resistance["price"]), from_index=int(resistance["index"])
        )
        if resistance and resistance.get("price") is not None
        else []
    )
    ll = (
        _horizontal_line(
            candles, price=float(support["price"]), from_index=int(support["index"])
        )
        if support and support.get("price") is not None
        else []
    )
    out: dict[str, list[dict[str, float | int]]] = {
        "hh": hh,
        "ll": ll,
        # Hub maps up→HH, down→LL for dual display
        "zone_high": hh,
        "zone_low": ll,
        "level": [],
    }
    # Optional active break level + thin zone around it
    if active and active.get("price") is not None and atr and atr > 0:
        px = float(active["price"])
        zpad = float(zone_atr_k) * float(atr)
        out["level"] = _horizontal_line(
            candles, price=px, from_index=int(active.get("index") or 0)
        )
        out["zone_high"] = hh or _horizontal_line(
            candles, price=px + zpad, from_index=int(active.get("index") or 0)
        )
        out["zone_low"] = ll or _horizontal_line(
            candles, price=px - zpad, from_index=int(active.get("index") or 0)
        )
    return out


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
    allow_retest_entry: bool = True,  # retouch/retest place (1m confirm gated upstream)
    break_entry_max_age_bars: int = 0,  # 0 = only forming break candle (no next-bar signal)
    break_sl_atr: float = 0.15,
    entry_zone_atr: float = 0.45,  # legacy pad; hard place band uses max_chase_pct (±0.05%)
    max_risk_atr: float = 0.75,
    max_risk_pct: float | None = None,  # e.g. $0.55 / $30 notional ≈ 1.83%
    rr_tp: float = 1.5,
    atr_length: int = 14,
    require_htf: bool = True,
    require_hh_ll: bool = True,  # BUY only prior HH; SELL only prior LL
    max_chase_pct: float = 0.0005,  # hard place: VBR level ±0.05% only
    # Human pullback: allow shallow reclaim through zone while waiting for dip.
    # Fail only when close pierces level by this % (0 = legacy strict zone_low/high).
    fail_through_pct: float = 0.0,
) -> VbrSnapshot:
    """Evaluate VBR on structure TF (default 15m) with optional 5m confirm + 1h filter."""
    base_notes: list[str] = []
    if require_hh_ll:
        base_notes.append("hh_ll_gate")
    closed = structure_candles[:-1] if len(structure_candles) > 1 else list(structure_candles)
    struct_marks = _hh_ll_structure_markers(
        structure_candles, pivot_n=pivot_n, lookback=level_lookback
    )
    if len(closed) < max(25, pivot_n * 2 + 5):
        return VbrSnapshot(
            ok=False,
            state="IDLE",
            side=None,
            reason="vbr_warming",
            rejects=("need_more_candles",),
            notes=tuple(base_notes),
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            markers=list(struct_marks),
        )

    atr = atr_wilder(structure_candles, atr_length)
    if atr is None or atr <= 0:
        return VbrSnapshot(
            ok=False,
            state="IDLE",
            side=None,
            reason="vbr_atr_not_ready",
            rejects=("atr_not_ready",),
            notes=tuple(base_notes),
            structure_tf=structure_tf,
            confirm_tf=confirm_tf,
            htf_tf=htf_tf,
            markers=list(struct_marks),
        )

    # Place levels: HH-only resistance / LL-only support when gate on.
    resistance = find_resistance_level(
        structure_candles,
        pivot_n=pivot_n,
        lookback=level_lookback,
        atr=atr,
        min_swing_atr=min_swing_atr,
        mode=level_mode,
        require_hh_ll=require_hh_ll,
    )
    support = find_support_level(
        structure_candles,
        pivot_n=pivot_n,
        lookback=level_lookback,
        atr=atr,
        min_swing_atr=min_swing_atr,
        mode=level_mode,
        require_hh_ll=require_hh_ll,
    )
    # Raw (any swing) extreme — used when no HH/LL exists, and for Miss only if HH/LL exists above/below.
    raw_resistance = (
        find_resistance_level(
            structure_candles,
            pivot_n=pivot_n,
            lookback=level_lookback,
            atr=atr,
            min_swing_atr=min_swing_atr,
            mode=level_mode,
            require_hh_ll=False,
        )
        if require_hh_ll
        else resistance
    )
    raw_support = (
        find_support_level(
            structure_candles,
            pivot_n=pivot_n,
            lookback=level_lookback,
            atr=atr,
            min_swing_atr=min_swing_atr,
            mode=level_mode,
            require_hh_ll=False,
        )
        if require_hh_ll
        else support
    )
    # Place ONLY real HH (BUY) / LL (SELL). Never promote LH/HL extremes into place
    # (VVV bug: LH break → BUY). No HH/LL → wait (not place, not false MISS).
    place_resistance = resistance
    place_support = support
    if require_hh_ll:
        if place_resistance is None and raw_resistance is not None:
            base_notes.append("no_hh_wait_extreme_chart_only")
        if place_support is None and raw_support is not None:
            base_notes.append("no_ll_wait_extreme_chart_only")

    # Strong-break: only while the *forming* candle is the break candle (same bar).
    # Next candle after close → no ENTRY from this path.
    if allow_break_entry and len(structure_candles) >= 2:
        form_i = len(structure_candles) - 1
        form_buy = _bar_break_at(
            structure_candles,
            form_i,
            side="BUY",
            level=place_resistance,
            atr=atr,
            vol_mult=vol_mult,
            min_break_atr=min_break_atr,
        )
        form_sell = _bar_break_at(
            structure_candles,
            form_i,
            side="SELL",
            level=place_support,
            atr=atr,
            vol_mult=vol_mult,
            min_break_atr=min_break_atr,
        )
        forming_hits = [c for c in (form_buy, form_sell) if c is not None]
        if forming_hits:
            fb = max(forming_hits, key=lambda x: float(x["volume_ratio"]))
            htf_ok_f = _htf_allows(fb["side"], htf_candles) if require_htf else True
            if htf_ok_f:
                snap = _strong_break_snapshot(
                    fb,
                    structure_candles=structure_candles,
                    atr=atr,
                    zone_atr_k=zone_atr_k,
                    break_sl_atr=break_sl_atr,
                    entry_zone_atr=entry_zone_atr,
                    max_chase_pct=max_chase_pct,
                    max_risk_atr=max_risk_atr,
                    max_risk_pct=max_risk_pct,
                    rr_tp=rr_tp,
                    structure_tf=structure_tf,
                    confirm_tf=confirm_tf,
                    htf_tf=htf_tf,
                    htf_ok=True,
                )
                # Keep BOTH sides on chart while highlighting the broken side
                snap.resistance_level = place_resistance
                snap.support_level = place_support
                snap.chart_lines = _dual_hh_ll_chart_lines(
                    resistance=place_resistance,
                    support=place_support,
                    candles=structure_candles,
                    active=snap.level,
                    atr=atr,
                    zone_atr_k=zone_atr_k,
                )
                # Merge HH/HL/LH/LL structure markers with break/ENTRY markers
                snap.markers = list(struct_marks) + list(snap.markers or [])
                extra = ["both_side_hh_ll"]
                if require_hh_ll:
                    extra = [*base_notes, "hh_ll_ok", "both_side_hh_ll"]
                snap.notes = tuple([*extra, *list(snap.notes or ())])
                return snap

        # Miss ONLY when a real HH/LL exists and price broke a lower LH / higher HL instead.
        if require_hh_ll and (resistance is not None or support is not None):
            raw_buy = _bar_break_at(
                structure_candles,
                form_i,
                side="BUY",
                level=raw_resistance,
                atr=atr,
                vol_mult=vol_mult,
                min_break_atr=min_break_atr,
            )
            raw_sell = _bar_break_at(
                structure_candles,
                form_i,
                side="SELL",
                level=raw_support,
                atr=atr,
                vol_mult=vol_mult,
                min_break_atr=min_break_atr,
            )
            raw_hits = [c for c in (raw_buy, raw_sell) if c is not None]
            if raw_hits:
                rb = max(raw_hits, key=lambda x: float(x["volume_ratio"]))
                lvl = rb.get("level") or {}
                lab = str(lvl.get("structure_label") or "") or None
                side_r: Side = rb["side"]  # type: ignore[assignment]
                # BUY: HH exists, broke a different LH below it → miss
                if (
                    side_r == "BUY"
                    and resistance is not None
                    and lab != "HH"
                    and float(lvl.get("price") or 0) < float(resistance.get("price") or 0) - 1e-12
                ):
                    return _non_hh_ll_miss_snapshot(
                        rb,
                        structure_candles=structure_candles,
                        atr=atr,
                        zone_atr_k=zone_atr_k,
                        reason="vbr_level_not_hh",
                        reject="level_not_hh",
                        structure_tf=structure_tf,
                        confirm_tf=confirm_tf,
                        htf_tf=htf_tf,
                        struct_marks=struct_marks,
                        extra_notes=tuple(base_notes),
                    )
                # SELL: LL exists, broke a different HL above it → miss
                if (
                    side_r == "SELL"
                    and support is not None
                    and lab != "LL"
                    and float(lvl.get("price") or 0) > float(support.get("price") or 0) + 1e-12
                ):
                    return _non_hh_ll_miss_snapshot(
                        rb,
                        structure_candles=structure_candles,
                        atr=atr,
                        zone_atr_k=zone_atr_k,
                        reason="vbr_level_not_ll",
                        reject="level_not_ll",
                        structure_tf=structure_tf,
                        confirm_tf=confirm_tf,
                        htf_tf=htf_tf,
                        struct_marks=struct_marks,
                        extra_notes=tuple(base_notes),
                    )

    # Scan newest closed bars for a fresh break within max_wait_bars window end
    buy_break = _scan_break(
        closed,
        side="BUY",
        level=place_resistance,
        atr=atr,
        vol_mult=vol_mult,
        min_break_atr=min_break_atr,
        max_age_bars=max_wait_bars + 2,
    )
    sell_break = _scan_break(
        closed,
        side="SELL",
        level=place_support,
        atr=atr,
        vol_mult=vol_mult,
        min_break_atr=min_break_atr,
        max_age_bars=max_wait_bars + 2,
    )

    # Prefer the more recent break
    candidates = [c for c in (buy_break, sell_break) if c is not None]
    if not candidates:
        # Idle: always draw BOTH place levels — resistance (up/BUY) + support (down/SELL)
        place_res = place_resistance
        place_sup = place_support
        wait_reason = "vbr_waiting_break"
        wait_rejects: list[str] = ["no_volume_breakout"]
        if require_hh_ll and place_res is None and place_sup is None:
            wait_reason = "vbr_waiting_hh_ll"
            wait_rejects = ["no_hh_resistance", "no_ll_support"]
        elif require_hh_ll:
            if resistance is None and place_res is not None:
                wait_rejects = ["no_hh_using_extreme", "watching_break"]
            elif support is None and place_sup is not None:
                wait_rejects = ["no_ll_using_extreme", "watching_break"]
            elif place_res is None:
                wait_rejects = ["no_hh_resistance", "watching_ll_only"]
            elif place_sup is None:
                wait_rejects = ["no_ll_support", "watching_hh_only"]
        markers: list[dict[str, Any]] = list(struct_marks)
        for lvl, default_side in ((place_res, "BUY"), (place_sup, "SELL")):
            if not lvl:
                continue
            tag = _level_tag(lvl)
            markers.append(
                {
                    "time": int(lvl["time"]),
                    "price": float(lvl["price"]),
                    "position": "aboveBar" if lvl.get("kind") == "resistance" else "belowBar",
                    "color": "#3ecf8e" if tag == "HH" else "#f07178" if tag == "LL" else "#e6c07b",
                    "shape": "circle",
                    "text": tag,
                    "kind": "hh_ll" if tag in {"HH", "HL", "LH", "LL"} else "vbr",
                    "structure_label": lvl.get("structure_label"),
                    "side": default_side,
                }
            )
        lines = _dual_hh_ll_chart_lines(
            resistance=place_res,
            support=place_sup,
            candles=structure_candles,
            atr=atr,
            zone_atr_k=zone_atr_k,
        )
        zone_low = float(place_sup["price"]) if place_sup else None
        zone_high = float(place_res["price"]) if place_res else None
        return VbrSnapshot(
            ok=False,
            state="IDLE",
            side=None,
            reason=wait_reason,
            rejects=tuple(wait_rejects),
            notes=tuple([*base_notes, "both_side_hh_ll"]),
            level=place_res or place_sup,
            resistance_level=place_res,
            support_level=place_sup,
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
    tag = _level_tag(level)
    markers = list(struct_marks) + [
        {
            "time": int(level["time"]),
            "price": level_px,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#e6c07b",
            "shape": "circle",
            "text": tag,
            "kind": "hh_ll" if tag in {"HH", "HL", "LH", "LL"} else "vbr",
            "structure_label": level.get("structure_label"),
            "side": side,
        },
        {
            "time": break_t,
            "price": level_px,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "BREAK",
            "kind": "vbr",
            "side": side,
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
    # Human pullback softens this — shallow dips into the zone are the entry, not a fail.
    lvl_px = float((level or {}).get("price") or 0)
    fail_pct = max(0.0, float(fail_through_pct or 0.0)) / 100.0
    if fail_pct > 0 and lvl_px > 0:
        buy_fail_under = lvl_px * (1.0 - fail_pct)
        sell_fail_over = lvl_px * (1.0 + fail_pct)
    else:
        buy_fail_under = float(zone_low)
        sell_fail_over = float(zone_high)
    for j in range(break_i + 1, len(closed)):
        c = float(closed[j].get("close") or 0)
        if side == "BUY" and c < buy_fail_under:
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
        if side == "SELL" and c > sell_fail_over:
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
    # Human mode uses the same soft fail-through band as closed-bar retest fail.
    forming_early = structure_candles[-1] if structure_candles else None
    if forming_early is not None:
        fc = float(forming_early.get("close") or 0)
        fh = float(forming_early.get("high") or 0)
        fl = float(forming_early.get("low") or 0)
        buy_wick_fail = buy_fail_under - 0.1 * atr
        sell_wick_fail = sell_fail_over + 0.1 * atr
        if side == "BUY" and (fc < buy_fail_under or fl < buy_wick_fail):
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
        if side == "SELL" and (fc > sell_fail_over or fh > sell_wick_fail):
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


def _non_hh_ll_miss_snapshot(
    br: dict[str, Any],
    *,
    structure_candles: list[dict[str, Any]],
    atr: float,
    zone_atr_k: float,
    reason: str,
    reject: str,
    structure_tf: str,
    confirm_tf: str,
    htf_tf: str,
    struct_marks: list[dict[str, Any]],
    extra_notes: tuple[str, ...] = (),
) -> VbrSnapshot:
    """Volume break of HL/LH/unlabeled swing — Miss only; no ENTRY/Live."""
    side: Side = br["side"]  # type: ignore[assignment]
    level = br["level"] or {}
    break_i = int(br["index"])
    break_t = int(br["time"])
    vol_r = float(br["volume_ratio"])
    level_px = float(level.get("price") or 0)
    zpad = zone_atr_k * atr
    zone_low = level_px - zpad
    zone_high = level_px + zpad
    tag = _level_tag(level)  # HL / LH / LVL
    lines = _chart_level_lines(
        level=level_px,
        zone_low=zone_low,
        zone_high=zone_high,
        candles=structure_candles,
        from_index=int(level.get("index") or 0),
    )
    markers: list[dict[str, Any]] = list(struct_marks) + [
        {
            "time": int(level.get("time") or break_t),
            "price": level_px,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#94a3b8",
            "shape": "circle",
            "text": tag,
            "kind": "hh_ll",
            "structure_label": level.get("structure_label"),
            "side": side,
        },
        {
            "time": break_t,
            "price": level_px,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#94a3b8",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "MISS",
            "kind": "vbr",
            "side": side,
        },
    ]
    lab = str(level.get("structure_label") or "swing")
    return VbrSnapshot(
        ok=False,
        state="INVALID",
        side=side,
        reason=reason,
        rejects=(reject, f"broke_{lab.lower()}_not_hh_ll"),
        notes=tuple(
            [
                *extra_notes,
                "break_ok",
                "hh_ll_gate",
                reject,
                f"structure_label={lab}",
                f"vol={vol_r:.2f}",
            ]
        ),
        score=0.0,
        signal_id=f"{side}:vbr_break:{break_t}",
        level=level,
        zone_low=zone_low,
        zone_high=zone_high,
        break_time=break_t,
        break_index=break_i,
        break_volume_ratio=round(vol_r, 3),
        atr=atr,
        structure_tf=structure_tf,
        confirm_tf=confirm_tf,
        htf_tf=htf_tf,
        chart_lines=lines,
        markers=markers,
    )


def _strong_break_snapshot(
    br: dict[str, Any],
    *,
    structure_candles: list[dict[str, Any]],
    atr: float,
    zone_atr_k: float,
    break_sl_atr: float,
    entry_zone_atr: float = 0.45,
    max_chase_pct: float = 0.0005,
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
    # Hard place band: VBR level ± max_chase_pct (default 0.05% up/down) — never widen with ATR
    chase = max(0.0005, float(max_chase_pct)) if float(max_chase_pct) > 0 else 0.0005
    ez = float(level_px) * chase if level_px > 0 else max(0.15, float(entry_zone_atr)) * atr
    entry_lo = level_px - ez
    entry_hi = level_px + ez
    bar = structure_candles[break_i]
    mark = float(bar.get("close") or 0)
    lines = _chart_level_lines(
        level=level_px,
        zone_low=entry_lo,
        zone_high=entry_hi,
        candles=structure_candles,
        from_index=int(level["index"]),
    )
    tag = _level_tag(level)
    markers: list[dict[str, Any]] = [
        {
            "time": int(level["time"]),
            "price": level_px,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#e6c07b",
            "shape": "circle",
            "text": tag,
            "kind": "hh_ll" if tag in {"HH", "HL", "LH", "LL"} else "vbr",
            "structure_label": level.get("structure_label"),
            "side": side,
        },
        {
            "time": break_t,
            "price": level_px,
            "position": "aboveBar" if side == "BUY" else "belowBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "BREAK",
            "kind": "vbr",
            "side": side,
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
    # Reclaimed through the ±chase band → invalidate; inside band is still placeable
    if side == "BUY" and mark < float(entry_lo):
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
    if side == "SELL" and mark > float(entry_hi):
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
    # Outside ±place band on break bar → still arm setup (signal via 1m); place waits for zone
    if mark < float(entry_lo) or mark > float(entry_hi):
        ext = abs(mark - level_px) / atr if atr else 0.0
        return VbrSnapshot(
            ok=False,
            state="BREAK_WATCH",
            side=side,
            reason="vbr_waiting_retest",
            rejects=["wait_place_in_band", "no_chase_past_hh_ll"],
            notes=(
                "break_ok",
                "strong_break_armed",
                "wait_place_zone_0.05pct",
                f"vol={vol_r:.2f}",
                f"ext_atr={ext:.2f}",
            ),
            level=level,
            zone_low=entry_lo,
            zone_high=entry_hi,
            break_time=break_t,
            break_index=break_i,
            break_volume_ratio=round(vol_r, 3),
            atr=atr,
            htf_ok=htf_ok,
            late_pump=True,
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
            "price": level_px,  # pin ENTRY marker to HH/LL break level (not chase tip)
            "position": "belowBar" if side == "BUY" else "aboveBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "ENTRY",
            "kind": "vbr",
            "side": side,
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
            "near_hh_ll_level",
            "entry_zone_gate",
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
