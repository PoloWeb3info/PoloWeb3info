"""Momentum cool-down / anti-chase place gate (Option A).

After 4h Reg arm + 1h Reg + 2h Stoch confirm, block place while price is still
extended mid-pump (BUY) or mid-dump (SELL). Allow after a pullback toward Reg
base and/or RSI cool from extreme, preferring entries nearer the pullback extreme.

No order-book. Not a profitability promise.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal, Sequence

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class CoolDownResult:
    ok: bool
    reason: str  # cool_down_ok | waiting_cool_down | anti_chase_skipped
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    metrics: dict[str, float | int | bool | None] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _ohlc(rows: Sequence[Any]) -> list[dict[str, float]]:
    out: list[dict[str, float]] = []
    for row in rows:
        if isinstance(row, dict):
            o = float(row.get("open") or row.get("o") or 0.0)
            h = float(row.get("high") or row.get("h") or 0.0)
            l = float(row.get("low") or row.get("l") or 0.0)
            c = float(row.get("close") or row.get("c") or 0.0)
            v = float(row.get("volume") or row.get("v") or 0.0)
        else:
            o = float(getattr(row, "open", 0.0))
            h = float(getattr(row, "high", 0.0))
            l = float(getattr(row, "low", 0.0))
            c = float(getattr(row, "close", 0.0))
            v = float(getattr(row, "volume", 0.0))
        if c <= 0:
            continue
        out.append({"open": o, "high": h, "low": l, "close": c, "volume": v})
    return out


def _atr(bars: list[dict[str, float]], length: int) -> float | None:
    if len(bars) < length + 1:
        return None
    trs: list[float] = []
    for i in range(1, len(bars)):
        h = bars[i]["high"]
        l = bars[i]["low"]
        pc = bars[i - 1]["close"]
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    window = trs[-length:]
    if not window:
        return None
    return sum(window) / len(window)


def compute_rsi(closes: Sequence[float], length: int = 14) -> float | None:
    """Simple RSI(length) on close series; None if not enough bars."""
    closes_f = [float(c) for c in closes]
    if len(closes_f) < length + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(-length, 0):
        delta = closes_f[i] - closes_f[i - 1]
        if delta >= 0:
            gains += delta
        else:
            losses -= delta
    avg_gain = gains / length
    avg_loss = losses / length
    if avg_loss <= 1e-12:
        return 100.0 if avg_gain > 0 else 50.0
    rs = avg_gain / avg_loss
    return 100.0 - (100.0 / (1.0 + rs))


def _rsi(closes: list[float], length: int) -> float | None:
    return compute_rsi(closes, length)


def evaluate_anti_chase(
    *,
    side: Side,
    candles: Sequence[Any] | None,
    last_base: float | None = None,
    atr_length: int = 14,
    atr_stretch: float = 1.75,
    consecutive_bars: int = 3,
    volume_climax_mult: float = 2.0,
    rsi_length: int = 14,
    rsi_hot: float = 70.0,
    rsi_cold: float = 30.0,
    rsi_cool_buy_max: float = 55.0,
    rsi_cool_sell_min: float = 45.0,
    pullback_atr: float = 0.5,
    near_base_atr: float = 1.0,
    near_extreme_atr: float = 0.75,
    lookback: int = 12,
    drop_forming: bool = True,
) -> CoolDownResult:
    """
    Return ok=True when not mid-chase (or already cooled).
    ok=False → reason waiting_cool_down with anti_chase reject tag.
    """
    if candles is None:
        return CoolDownResult(
            ok=True,
            reason="anti_chase_skipped",
            notes=("anti_chase_skipped_no_candles",),
        )

    bars = _ohlc(candles)
    if drop_forming and len(bars) >= 2:
        bars = bars[:-1]
    need = max(atr_length + 2, rsi_length + 2, lookback + 2, consecutive_bars + 2, 20)
    if len(bars) < need:
        return CoolDownResult(
            ok=True,
            reason="anti_chase_skipped",
            notes=("anti_chase_skipped_short_history",),
            metrics={"bars": len(bars)},
        )

    atr = _atr(bars, atr_length)
    closes = [b["close"] for b in bars]
    rsi = _rsi(closes, rsi_length)
    # Recent RSI peak/trough for "cooled from extreme"
    rsi_hist: list[float] = []
    for end in range(rsi_length + 1, len(closes) + 1):
        val = _rsi(closes[:end], rsi_length)
        if val is not None:
            rsi_hist.append(val)
    rsi_recent = rsi_hist[-lookback:] if rsi_hist else []
    rsi_max = max(rsi_recent) if rsi_recent else None
    rsi_min = min(rsi_recent) if rsi_recent else None

    window = bars[-lookback:]
    last = bars[-1]
    close = last["close"]
    swing_high = max(b["high"] for b in window)
    swing_low = min(b["low"] for b in window)
    atr_v = float(atr) if atr and atr > 0 else None

    # Consecutive strong same-direction closed bars
    consec = 0
    for b in reversed(bars):
        body = b["close"] - b["open"]
        rng = max(b["high"] - b["low"], 1e-12)
        if side == "BUY":
            strong = body > 0 and abs(body) >= 0.45 * rng
        else:
            strong = body < 0 and abs(body) >= 0.45 * rng
        if not strong:
            break
        consec += 1

    stretch: float | None = None
    if atr_v is not None:
        if side == "BUY":
            stretch = (close - swing_low) / atr_v
        else:
            stretch = (swing_high - close) / atr_v

    vols = [b["volume"] for b in bars[-(atr_length + 1) : -1]]
    avg_vol = (sum(vols) / len(vols)) if vols else 0.0
    climax = bool(avg_vol > 0 and last["volume"] >= volume_climax_mult * avg_vol)
    prev = bars[-2]
    if side == "BUY":
        follow_through = close >= prev["high"] or close >= prev["close"] * 1.002
        climax_ft = climax and follow_through and close >= prev["close"]
    else:
        follow_through = close <= prev["low"] or close <= prev["close"] * 0.998
        climax_ft = climax and follow_through and close <= prev["close"]

    extended_consec = consec >= max(1, int(consecutive_bars))
    extended_stretch = stretch is not None and stretch >= float(atr_stretch)
    extended = extended_consec or extended_stretch or climax_ft

    metrics: dict[str, float | int | bool | None] = {
        "atr": round(atr_v, 8) if atr_v is not None else None,
        "rsi": round(rsi, 2) if rsi is not None else None,
        "rsi_max": round(rsi_max, 2) if rsi_max is not None else None,
        "rsi_min": round(rsi_min, 2) if rsi_min is not None else None,
        "stretch": round(stretch, 3) if stretch is not None else None,
        "consecutive": consec,
        "climax_follow_through": climax_ft,
        "extended": extended,
        "close": close,
        "swing_high": swing_high,
        "swing_low": swing_low,
        "last_base": float(last_base) if last_base is not None else None,
    }

    if not extended:
        return CoolDownResult(
            ok=True,
            reason="cool_down_ok",
            notes=("not_extended",),
            metrics=metrics,
        )

    # --- Cool evidence ---
    pullback_ok = False
    near_base_ok = False
    rsi_cool_ok = False
    near_extreme_ok = False
    notes: list[str] = ["extended"]

    if atr_v is not None:
        if side == "BUY":
            pull_from_high = (swing_high - close) / atr_v
            pullback_ok = pull_from_high >= float(pullback_atr)
            near_extreme_ok = (close - swing_low) <= float(near_extreme_atr) * atr_v
            if last_base is not None and float(last_base) > 0:
                # Approaching / below-ish Reg base from an extended pump
                near_base_ok = abs(close - float(last_base)) <= float(near_base_atr) * atr_v or (
                    close <= float(last_base) + float(near_base_atr) * atr_v
                    and close < swing_high - float(pullback_atr) * atr_v
                )
        else:
            bounce_from_low = (close - swing_low) / atr_v
            pullback_ok = bounce_from_low >= float(pullback_atr)
            near_extreme_ok = (swing_high - close) <= float(near_extreme_atr) * atr_v
            if last_base is not None and float(last_base) > 0:
                near_base_ok = abs(close - float(last_base)) <= float(near_base_atr) * atr_v or (
                    close >= float(last_base) - float(near_base_atr) * atr_v
                    and close > swing_low + float(pullback_atr) * atr_v
                )
        metrics["pull_atr"] = round(
            (swing_high - close) / atr_v if side == "BUY" else (close - swing_low) / atr_v,
            3,
        )

    if rsi is not None:
        if side == "BUY":
            rsi_cool_ok = (
                rsi_max is not None
                and rsi_max >= float(rsi_hot)
                and rsi <= float(rsi_cool_buy_max)
            )
        else:
            rsi_cool_ok = (
                rsi_min is not None
                and rsi_min <= float(rsi_cold)
                and rsi >= float(rsi_cool_sell_min)
            )

    cool_signal = pullback_ok or near_base_ok or rsi_cool_ok
    if pullback_ok:
        notes.append("pullback_ok")
    if near_base_ok:
        notes.append("near_reg_base")
    if rsi_cool_ok:
        notes.append("rsi_cooled")
    if near_extreme_ok:
        notes.append("near_pullback_extreme")

    metrics.update(
        {
            "pullback_ok": pullback_ok,
            "near_base_ok": near_base_ok,
            "rsi_cool_ok": rsi_cool_ok,
            "near_extreme_ok": near_extreme_ok,
        }
    )

    # Prefer nearer pullback extreme once cool evidence exists
    if cool_signal and near_extreme_ok:
        return CoolDownResult(
            ok=True,
            reason="cool_down_ok",
            notes=tuple(dict.fromkeys(notes + ["anti_chase_cleared"])),
            metrics=metrics,
        )

    if cool_signal and not near_extreme_ok:
        # Cooled but still not near extreme — keep waiting for better entry
        return CoolDownResult(
            ok=False,
            reason="waiting_cool_down",
            rejects=("anti_chase", "waiting_near_pullback_extreme"),
            notes=tuple(dict.fromkeys(notes + ["prefer_near_extreme"])),
            metrics=metrics,
        )

    why = []
    if extended_consec:
        why.append(f"consecutive_bars={consec}")
    if extended_stretch:
        why.append(f"atr_stretch={stretch:.2f}")
    if climax_ft:
        why.append("volume_climax_follow_through")
    return CoolDownResult(
        ok=False,
        reason="waiting_cool_down",
        rejects=("anti_chase", "still_extended", *why),
        notes=tuple(dict.fromkeys(notes + why)),
        metrics=metrics,
    )
