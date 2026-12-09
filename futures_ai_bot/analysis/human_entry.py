"""Human-style place gates: trend → level → pullback → confirm (no tip chase).

Mirrors how discretionary scalpers wait:
1. Setup already armed (VBR HH/LL break)
2. Price pulls back from the impulse tip toward the level
3. Mark sits in the entry zone near the level (not extended)
4. Then LTF strong candle may fire (handled by 1m gate)

Not a profitability promise — reduces tip-chase entries.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal, Sequence

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class HumanEntryGate:
    ok: bool
    reason: str
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    metrics: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _closed(candles: Sequence[dict[str, Any]] | None) -> list[dict[str, Any]]:
    if not candles:
        return []
    rows = list(candles)
    return rows[:-1] if len(rows) > 1 else rows


def _atr(bars: list[dict[str, Any]], length: int = 14) -> float | None:
    if len(bars) < length + 1:
        return None
    trs: list[float] = []
    for i in range(1, len(bars)):
        h = float(bars[i].get("high") or 0)
        l = float(bars[i].get("low") or 0)
        pc = float(bars[i - 1].get("close") or 0)
        if h <= 0 or l <= 0 or pc <= 0:
            continue
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    window = trs[-length:]
    if not window:
        return None
    return sum(window) / len(window)


def evaluate_human_pullback(
    *,
    side: Side,
    mark: float,
    level_px: float,
    candles: Sequence[dict[str, Any]] | None,
    atr_length: int = 14,
    lookback: int = 24,
    min_pullback_atr: float = 0.35,
    max_level_dist_pct: float = 0.45,
    drop_forming: bool = True,
) -> HumanEntryGate:
    """Pass only when mark pulled back from tip and sits near the break level."""
    m = float(mark or 0)
    lvl = float(level_px or 0)
    if side not in {"BUY", "SELL"}:
        return HumanEntryGate(
            ok=False, reason="human_need_side", rejects=("need_side",)
        )
    if m <= 0 or lvl <= 0:
        return HumanEntryGate(
            ok=False,
            reason="human_need_prices",
            rejects=("need_mark", "need_level"),
        )

    dist_pct = abs(m - lvl) / lvl * 100.0
    max_dist = max(0.05, float(max_level_dist_pct))
    metrics: dict[str, Any] = {
        "mark": m,
        "level": lvl,
        "dist_pct": round(dist_pct, 4),
        "max_level_dist_pct": max_dist,
        "side": side,
    }

    # Must be near the level — humans don't buy/sell the far tip
    if dist_pct > max_dist:
        return HumanEntryGate(
            ok=False,
            reason="waiting_pullback_to_level",
            rejects=("waiting_pullback_to_level", f"dist_pct={dist_pct:.3f}"),
            notes=("human_entry", "too_far_from_level", "no_tip_chase"),
            metrics=metrics,
        )

    bars = _closed(candles) if drop_forming else list(candles or [])
    n = max(8, int(lookback))
    if len(bars) < n:
        # Near level but no history — allow (1m confirm still required)
        return HumanEntryGate(
            ok=True,
            reason="human_near_level",
            notes=("human_entry", "pullback_history_short"),
            metrics=metrics,
        )

    window = bars[-n:]
    atr = _atr(bars, max(5, int(atr_length)))
    swing_high = max(float(b.get("high") or 0) for b in window)
    swing_low = min(float(b.get("low") or 0) for b in window)
    metrics.update(
        {
            "atr": round(atr, 8) if atr else None,
            "swing_high": swing_high,
            "swing_low": swing_low,
            "min_pullback_atr": min_pullback_atr,
        }
    )

    if atr is None or atr <= 0:
        return HumanEntryGate(
            ok=True,
            reason="human_near_level",
            notes=("human_entry", "atr_unavailable"),
            metrics=metrics,
        )

    need = max(0.1, float(min_pullback_atr)) * float(atr)
    if side == "BUY":
        # Pullback from local high toward support/HH retest
        pull = swing_high - m
        metrics["pull_from_extreme"] = round(pull, 8)
        metrics["pull_atr"] = round(pull / atr, 3)
        # Prefer not sitting on the absolute high
        if pull < need and m >= swing_high * 0.999:
            return HumanEntryGate(
                ok=False,
                reason="waiting_pullback_from_high",
                rejects=("waiting_pullback_from_high", "human_no_buy_tip"),
                notes=("human_entry", "need_dip_from_swing_high"),
                metrics=metrics,
            )
    else:
        pull = m - swing_low
        metrics["pull_from_extreme"] = round(pull, 8)
        metrics["pull_atr"] = round(pull / atr, 3)
        if pull < need and m <= swing_low * 1.001:
            return HumanEntryGate(
                ok=False,
                reason="waiting_pullback_from_low",
                rejects=("waiting_pullback_from_low", "human_no_sell_tip"),
                notes=("human_entry", "need_bounce_from_swing_low"),
                metrics=metrics,
            )

    return HumanEntryGate(
        ok=True,
        reason="human_pullback_ok",
        notes=("human_entry", "pullback_near_level"),
        metrics=metrics,
    )
