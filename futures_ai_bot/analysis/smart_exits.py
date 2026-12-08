"""Chart-based Smart SL/TP for Public Lead places.

SL from Reg Base / recent swing + ATR buffer, hard cash-risk cap.
TP = 1.5R or opposite Reg band (nearer usable ≥1R when possible).

No profitability promise.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Sequence

from futures_ai_bot.analysis.cool_down import _atr, _ohlc

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class SmartExitPlan:
    ok: bool
    reason: str
    side: str
    entry: float
    sl: float | None
    tp: float | None
    sl_dist: float | None = None
    tp_dist: float | None = None
    r_multiple: float | None = None
    risk_usd: float | None = None
    max_risk_usd: float | None = None
    notional_usdt: float | None = None
    quantity: float | None = None
    structure_sl: float | None = None
    clamped: bool = False
    tp_source: str | None = None  # rr_1_5 | opposite_band
    sl_source: str | None = None  # reg_base | swing | blend
    notes: tuple[str, ...] = ()
    metrics: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _swing_extreme(bars: list[dict[str, float]], *, side: Side, lookback: int) -> float | None:
    if not bars:
        return None
    window = bars[-max(3, int(lookback)) :]
    if side == "BUY":
        return min(b["low"] for b in window)
    return max(b["high"] for b in window)


def compute_smart_sl_tp(
    *,
    side: Side,
    entry: float,
    margin_usdt: float,
    leverage: float,
    last_base: float | None,
    last_upper: float | None,
    last_lower: float | None,
    candles: Sequence[Any] | None,
    max_sl_usd: float = 0.5,
    rr_tp: float = 1.5,
    atr_length: int = 14,
    atr_buffer: float = 0.25,
    swing_lookback: int = 12,
    quantity: float | None = None,
    min_r_for_band: float = 1.0,
    max_clamp_ratio: float = 2.0,
    drop_forming: bool = True,
) -> SmartExitPlan:
    """Compute direction-aware structure SL + capped cash risk + 1.5R/band TP.

    Extreme clamp (raw structure distance / max cash-risk distance >
    ``max_clamp_ratio``) → ok=False (skip place). No usable structure on the
    protective side → skip. Mild clamp under the ratio is still allowed.
    """
    side_u: Side = "BUY" if str(side).upper() == "BUY" else "SELL"
    entry_f = float(entry)
    if entry_f <= 0:
        return SmartExitPlan(ok=False, reason="invalid_entry", side=side_u, entry=entry_f)

    lev = max(1.0, float(leverage))
    margin = max(0.0, float(margin_usdt))
    notional = margin * lev
    if quantity is not None and float(quantity) > 0:
        qty = float(quantity)
        notional = max(notional, qty * entry_f)
    else:
        qty = (notional / entry_f) if entry_f > 0 else 0.0
    if qty <= 0 or notional <= 0:
        return SmartExitPlan(
            ok=False,
            reason="invalid_sizing",
            side=side_u,
            entry=entry_f,
            notes=("invalid_sizing",),
        )

    max_risk = max(0.01, float(max_sl_usd))
    max_dist = max_risk / qty  # absolute price distance for $max_risk loss
    # Equivalent pct ≈ max_risk / notional (e.g. 0.50/25 = 2%)

    bars = _ohlc(candles or [])
    if drop_forming and len(bars) >= 2:
        bars = bars[:-1]
    atr = _atr(bars, int(atr_length)) if len(bars) >= int(atr_length) + 2 else None
    atr_v = float(atr) if atr and atr > 0 else entry_f * 0.005
    buf = float(atr_buffer) * atr_v

    base = float(last_base) if last_base not in (None, 0, 0.0) else None
    swing = _swing_extreme(bars, side=side_u, lookback=int(swing_lookback))

    notes: list[str] = []
    sl_source = "fallback_cap"
    structure_sl: float | None = None

    if side_u == "BUY":
        candidates = [v for v in (base, swing) if v is not None and v < entry_f]
        if candidates:
            # Beyond the lower structure (base or swing low)
            structure_ref = min(candidates)
            structure_sl = structure_ref - buf
            sl_source = "reg_base" if base is not None and abs(structure_ref - base) < 1e-12 else "swing"
            if base is not None and swing is not None and abs(structure_ref - min(base, swing)) < 1e-12:
                if abs(min(base, swing) - base) < 1e-12 and abs(min(base, swing) - swing) < 1e-12:
                    sl_source = "blend"
                elif abs(structure_ref - base) <= abs(structure_ref - (swing or structure_ref)):
                    sl_source = "reg_base" if structure_ref == base else "swing"
            notes.append(f"structure_ref={structure_ref:.8g}")
        else:
            structure_sl = entry_f - max_dist
            notes.append("no_structure_below_entry")
    else:
        candidates = [v for v in (base, swing) if v is not None and v > entry_f]
        if candidates:
            structure_ref = max(candidates)
            structure_sl = structure_ref + buf
            sl_source = "reg_base" if base is not None and abs(structure_ref - base) < 1e-12 else "swing"
            notes.append(f"structure_ref={structure_ref:.8g}")
        else:
            structure_sl = entry_f + max_dist
            notes.append("no_structure_above_entry")

    assert structure_sl is not None
    raw_dist = abs(entry_f - structure_sl)
    has_structure = "no_structure_below_entry" not in notes and "no_structure_above_entry" not in notes
    if not has_structure:
        return SmartExitPlan(
            ok=False,
            reason="no_usable_structure_sl",
            side=side_u,
            entry=entry_f,
            sl=None,
            tp=None,
            structure_sl=structure_sl,
            clamped=False,
            notes=tuple(notes + ["require_structure_sl"]),
            max_risk_usd=max_risk,
            notional_usdt=round(notional, 6),
            quantity=qty,
            metrics={
                "max_dist": round(max_dist, 8),
                "raw_structure_dist": round(raw_dist, 8),
            },
        )

    clamp_ratio = (raw_dist / max_dist) if max_dist > 0 else float("inf")
    max_ratio = max(1.0, float(max_clamp_ratio))
    if clamp_ratio > max_ratio + 1e-12:
        return SmartExitPlan(
            ok=False,
            reason="structure_sl_too_wide",
            side=side_u,
            entry=entry_f,
            sl=None,
            tp=None,
            sl_dist=round(raw_dist, 8),
            structure_sl=float(structure_sl),
            clamped=True,
            sl_source=sl_source,
            notes=tuple(
                notes
                + [
                    f"clamp_ratio={clamp_ratio:.3f}",
                    f"max_clamp_ratio={max_ratio:.3f}",
                    "skip_extreme_clamp",
                ]
            ),
            max_risk_usd=max_risk,
            notional_usdt=round(notional, 6),
            quantity=qty,
            metrics={
                "atr": round(atr_v, 8),
                "max_dist": round(max_dist, 8),
                "max_dist_pct": round(100.0 * max_dist / entry_f, 4) if entry_f else None,
                "raw_structure_dist": round(raw_dist, 8),
                "clamp_ratio": round(clamp_ratio, 4),
                "max_clamp_ratio": max_ratio,
                "swing": swing,
                "last_base": base,
            },
        )

    clamped = False
    sl = float(structure_sl)
    if raw_dist > max_dist + 1e-12:
        clamped = True
        sl = entry_f - max_dist if side_u == "BUY" else entry_f + max_dist
        notes.append(f"clamped_from_{raw_dist:.8g}_to_{max_dist:.8g}")
        notes.append(f"clamp_ratio={clamp_ratio:.3f}")

    # Invalid if SL ends on wrong side of entry (or zero distance)
    if side_u == "BUY" and sl >= entry_f:
        return SmartExitPlan(
            ok=False,
            reason="sl_invalid_wrong_side",
            side=side_u,
            entry=entry_f,
            sl=sl,
            structure_sl=structure_sl,
            clamped=clamped,
            notes=tuple(notes + ["sl_wrong_side"]),
            max_risk_usd=max_risk,
            notional_usdt=round(notional, 6),
            quantity=qty,
        )
    if side_u == "SELL" and sl <= entry_f:
        return SmartExitPlan(
            ok=False,
            reason="sl_invalid_wrong_side",
            side=side_u,
            entry=entry_f,
            sl=sl,
            structure_sl=structure_sl,
            clamped=clamped,
            notes=tuple(notes + ["sl_wrong_side"]),
            max_risk_usd=max_risk,
            notional_usdt=round(notional, 6),
            quantity=qty,
        )

    sl_dist = abs(entry_f - sl)
    if sl_dist <= 0:
        return SmartExitPlan(
            ok=False,
            reason="sl_zero_distance",
            side=side_u,
            entry=entry_f,
            sl=sl,
            structure_sl=structure_sl,
            clamped=clamped,
            notes=tuple(notes),
            max_risk_usd=max_risk,
            notional_usdt=round(notional, 6),
            quantity=qty,
        )

    risk_usd = sl_dist * qty
    rr = max(0.5, float(rr_tp))
    tp_rr = entry_f + rr * sl_dist if side_u == "BUY" else entry_f - rr * sl_dist

    band: float | None = None
    if side_u == "BUY" and last_upper not in (None, 0, 0.0):
        band = float(last_upper)
    elif side_u == "SELL" and last_lower not in (None, 0, 0.0):
        band = float(last_lower)

    min_r = max(0.5, float(min_r_for_band))
    candidates_tp: list[tuple[str, float, float]] = []  # source, price, dist
    dist_rr = abs(tp_rr - entry_f)
    candidates_tp.append(("rr_1_5", tp_rr, dist_rr))
    if band is not None:
        if side_u == "BUY" and band > entry_f:
            dist_b = band - entry_f
            candidates_tp.append(("opposite_band", band, dist_b))
        elif side_u == "SELL" and band < entry_f:
            dist_b = entry_f - band
            candidates_tp.append(("opposite_band", band, dist_b))

    usable = [(s, p, d) for s, p, d in candidates_tp if d + 1e-12 >= min_r * sl_dist]
    if usable:
        # Nearer usable target (≥1R)
        usable.sort(key=lambda x: x[2])
        # If both far beyond 1.5R and include rr, prefer rr when band is farther
        tp_source, tp, tp_dist = usable[0]
        if len(usable) > 1:
            # Prefer nearer; if distances almost equal prefer rr_1_5
            near_s, near_p, near_d = usable[0]
            other = [u for u in usable if u[0] != near_s]
            if other and abs(other[0][2] - near_d) / max(near_d, 1e-12) < 0.02:
                rr_hit = next((u for u in usable if u[0] == "rr_1_5"), None)
                if rr_hit:
                    tp_source, tp, tp_dist = rr_hit
            else:
                tp_source, tp, tp_dist = near_s, near_p, near_d
    else:
        # Both short of 1R or no band — prefer 1.5R
        tp_source, tp, tp_dist = "rr_1_5", tp_rr, dist_rr
        notes.append("band_below_min_r_prefer_rr")

    # If band was nearer but we want "if both far, prefer 1.5R":
    # when both usable and both distances > 1.5R * sl_dist, pick rr
    if usable and len(usable) >= 2:
        far_thr = rr * sl_dist
        if all(d >= far_thr - 1e-12 for _, _, d in usable):
            rr_hit = next((u for u in usable if u[0] == "rr_1_5"), None)
            if rr_hit:
                tp_source, tp, tp_dist = rr_hit
                notes.append("both_far_prefer_rr")

    r_mult = (tp_dist / sl_dist) if sl_dist > 0 else None

    metrics = {
        "atr": round(atr_v, 8),
        "atr_buffer": float(atr_buffer),
        "buffer_abs": round(buf, 8),
        "max_dist": round(max_dist, 8),
        "max_dist_pct": round(100.0 * max_dist / entry_f, 4) if entry_f else None,
        "swing": swing,
        "last_base": base,
        "last_upper": float(last_upper) if last_upper not in (None, 0, 0.0) else None,
        "last_lower": float(last_lower) if last_lower not in (None, 0, 0.0) else None,
        "raw_structure_dist": round(raw_dist, 8),
        "clamp_ratio": round(clamp_ratio, 4),
        "max_clamp_ratio": max_ratio,
    }

    return SmartExitPlan(
        ok=True,
        reason="smart_sl_tp_ok",
        side=side_u,
        entry=entry_f,
        sl=float(sl),
        tp=float(tp),
        sl_dist=round(sl_dist, 8),
        tp_dist=round(tp_dist, 8),
        r_multiple=round(float(r_mult), 4) if r_mult is not None else None,
        risk_usd=round(risk_usd, 6),
        max_risk_usd=max_risk,
        notional_usdt=round(notional, 6),
        quantity=qty,
        structure_sl=float(structure_sl),
        clamped=clamped,
        tp_source=tp_source,
        sl_source=sl_source,
        notes=tuple(notes),
        metrics=metrics,
    )
