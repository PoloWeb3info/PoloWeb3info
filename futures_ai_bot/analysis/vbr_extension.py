"""Anti-high-chase / exhaustion gates for VBR scalping.

Why losses: instant 1m place after HH break often buys the *tip* of the impulse.
Price mean-reverts a bit → hits 0.7% SL before 1.2% TP.

Detect "high → likely back":
1. Hard extension past break HH/LL (percent) — never chase the tip
2. Local-range position — BUY blocked in top slice until pullback
3. Exhaustion — hot RSI + consecutive impulse bars (via cool_down)

Not a profitability promise; reduces tip-chase entries.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal, Sequence

from futures_ai_bot.analysis.cool_down import CoolDownResult, compute_rsi, evaluate_anti_chase

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class ExtensionGate:
    ok: bool
    reason: str
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    metrics: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def extension_from_level(
    *,
    side: Side,
    mark: float,
    level_px: float,
    max_extension_pct: float = 0.25,
) -> ExtensionGate:
    """Block when mark is too far beyond the break HH (BUY) / LL (SELL).

    Allows a small overrun (default 0.25%) so break+1m can still place near
    the level, but rejects tip-chase (the 90%-lose pattern).
    """
    m = float(mark or 0)
    lvl = float(level_px or 0)
    cap = max(0.0, float(max_extension_pct)) / 100.0
    if m <= 0 or lvl <= 0:
        return ExtensionGate(
            ok=False,
            reason="extension_need_prices",
            rejects=("need_mark", "need_vbr_level"),
        )
    if side == "BUY":
        dist_pct = (m - lvl) / lvl * 100.0
        # Below level is fine for retouch; above by more than cap = chase tip
        if m > lvl * (1.0 + cap):
            return ExtensionGate(
                ok=False,
                reason="chase_past_hh",
                rejects=("chase_past_hh", "wait_pullback_to_level", f"ext_pct={dist_pct:.3f}"),
                notes=("high_tip_entry_blocked", "expect_mean_revert_from_high"),
                metrics={
                    "side": side,
                    "mark": m,
                    "level": lvl,
                    "extension_pct": round(dist_pct, 4),
                    "max_extension_pct": max_extension_pct,
                },
            )
    else:
        dist_pct = (lvl - m) / lvl * 100.0
        if m < lvl * (1.0 - cap):
            return ExtensionGate(
                ok=False,
                reason="chase_past_ll",
                rejects=("chase_past_ll", "wait_bounce_to_level", f"ext_pct={dist_pct:.3f}"),
                notes=("low_tip_entry_blocked", "expect_mean_revert_from_low"),
                metrics={
                    "side": side,
                    "mark": m,
                    "level": lvl,
                    "extension_pct": round(dist_pct, 4),
                    "max_extension_pct": max_extension_pct,
                },
            )
        dist_pct = -dist_pct if m > lvl else dist_pct
    dist = (m - lvl) / lvl * 100.0 if side == "BUY" else (lvl - m) / lvl * 100.0
    return ExtensionGate(
        ok=True,
        reason="extension_ok",
        notes=("within_extension_cap",),
        metrics={
            "side": side,
            "mark": m,
            "level": lvl,
            "extension_pct": round(dist, 4),
            "max_extension_pct": max_extension_pct,
        },
    )


def near_range_extreme(
    candles: Sequence[dict[str, Any]] | None,
    *,
    side: Side,
    lookback: int = 20,
    top_pct: float = 15.0,
    drop_forming: bool = True,
) -> ExtensionGate:
    """BUY blocked when close sits in the top ``top_pct`` of recent range (no room).

    Classic scalping rule: don't buy the high of the box — wait for pullback /
    rejection. Mirror for SELL at range lows.
    """
    if not candles:
        return ExtensionGate(ok=True, reason="range_skipped_no_candles", notes=("range_skip",))
    rows = list(candles)
    if drop_forming and len(rows) >= 2:
        rows = rows[:-1]
    n = max(5, int(lookback))
    if len(rows) < n:
        return ExtensionGate(ok=True, reason="range_skipped_short", notes=("range_skip",))
    window = rows[-n:]
    hi = max(float(b.get("high") or 0) for b in window)
    lo = min(float(b.get("low") or 0) for b in window)
    close = float(window[-1].get("close") or 0)
    if hi <= lo or close <= 0:
        return ExtensionGate(ok=True, reason="range_skipped_flat", notes=("range_skip",))
    pos = (close - lo) / (hi - lo) * 100.0  # 100 = at high
    band = max(1.0, min(40.0, float(top_pct)))
    metrics = {
        "range_high": hi,
        "range_low": lo,
        "close": close,
        "range_pos_pct": round(pos, 2),
        "top_pct": band,
        "lookback": n,
    }
    if side == "BUY" and pos >= (100.0 - band):
        return ExtensionGate(
            ok=False,
            reason="buy_at_range_high",
            rejects=("buy_at_range_high", "wait_pullback_from_high"),
            notes=("high_reversal_risk", "no_buy_top_of_box"),
            metrics=metrics,
        )
    if side == "SELL" and pos <= band:
        return ExtensionGate(
            ok=False,
            reason="sell_at_range_low",
            rejects=("sell_at_range_low", "wait_bounce_from_low"),
            notes=("low_reversal_risk", "no_sell_bottom_of_box"),
            metrics=metrics,
        )
    return ExtensionGate(
        ok=True,
        reason="range_pos_ok",
        notes=("not_at_range_extreme",),
        metrics=metrics,
    )


def rsi_exhaustion(
    candles: Sequence[dict[str, Any]] | None,
    *,
    side: Side,
    length: int = 14,
    hot: float = 70.0,
    cold: float = 30.0,
    drop_forming: bool = True,
) -> ExtensionGate:
    """Hot RSI at highs (BUY) / cold RSI at lows (SELL) → wait cool-down."""
    if not candles:
        return ExtensionGate(ok=True, reason="rsi_skipped", notes=("rsi_skip",))
    rows = list(candles)
    if drop_forming and len(rows) >= 2:
        rows = rows[:-1]
    closes = [float(b.get("close") or 0) for b in rows if float(b.get("close") or 0) > 0]
    rsi = compute_rsi(closes, max(2, int(length)))
    if rsi is None:
        return ExtensionGate(ok=True, reason="rsi_skipped_short", notes=("rsi_skip",))
    metrics = {"rsi": round(rsi, 2), "hot": hot, "cold": cold}
    if side == "BUY" and rsi >= float(hot):
        return ExtensionGate(
            ok=False,
            reason="rsi_hot_at_high",
            rejects=("rsi_hot_at_high", "wait_rsi_cool"),
            notes=("exhaustion_long", "high_likely_to_fade"),
            metrics=metrics,
        )
    if side == "SELL" and rsi <= float(cold):
        return ExtensionGate(
            ok=False,
            reason="rsi_cold_at_low",
            rejects=("rsi_cold_at_low", "wait_rsi_cool"),
            notes=("exhaustion_short", "low_likely_to_bounce"),
            metrics=metrics,
        )
    return ExtensionGate(ok=True, reason="rsi_ok", notes=("rsi_not_extreme",), metrics=metrics)


def vbr_high_reversal_gate(
    *,
    side: Side,
    mark: float,
    level_px: float,
    candles_5m: Sequence[dict[str, Any]] | None,
    max_extension_pct: float = 0.25,
    range_lookback: int = 20,
    range_top_pct: float = 15.0,
    rsi_length: int = 14,
    rsi_hot: float = 70.0,
    rsi_cold: float = 30.0,
    require_anti_chase: bool = True,
    anti_chase_kwargs: dict[str, Any] | None = None,
) -> ExtensionGate:
    """Combined place filter: extension + range extreme + RSI + cool-down."""
    notes: list[str] = []
    metrics: dict[str, Any] = {}

    ext = extension_from_level(
        side=side, mark=mark, level_px=level_px, max_extension_pct=max_extension_pct
    )
    metrics["extension"] = ext.metrics
    if not ext.ok:
        return ext

    rng = near_range_extreme(
        candles_5m, side=side, lookback=range_lookback, top_pct=range_top_pct
    )
    metrics["range"] = rng.metrics
    notes.extend(rng.notes)
    if not rng.ok:
        return ExtensionGate(
            ok=False,
            reason=rng.reason,
            rejects=rng.rejects,
            notes=tuple(notes),
            metrics=metrics,
        )

    rsi_g = rsi_exhaustion(
        candles_5m, side=side, length=rsi_length, hot=rsi_hot, cold=rsi_cold
    )
    metrics["rsi"] = rsi_g.metrics
    notes.extend(rsi_g.notes)
    if not rsi_g.ok:
        return ExtensionGate(
            ok=False,
            reason=rsi_g.reason,
            rejects=rsi_g.rejects,
            notes=tuple(notes),
            metrics=metrics,
        )

    cool: CoolDownResult | None = None
    if require_anti_chase:
        kw = dict(anti_chase_kwargs or {})
        cool = evaluate_anti_chase(
            side=side,
            candles=candles_5m,
            last_base=float(level_px) if level_px else None,
            **kw,
        )
        metrics["cool_down"] = cool.as_dict()
        notes.extend(cool.notes)
        if not cool.ok:
            return ExtensionGate(
                ok=False,
                reason="waiting_cool_down",
                rejects=tuple(cool.rejects) or ("anti_chase", "waiting_cool_down"),
                notes=tuple([*notes, "high_chase_cool_down"]),
                metrics=metrics,
            )

    return ExtensionGate(
        ok=True,
        reason="high_reversal_filters_ok",
        notes=tuple([*notes, "safe_from_tip_chase"]),
        metrics=metrics,
    )
