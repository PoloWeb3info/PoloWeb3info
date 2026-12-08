"""Momentum cool-down / anti-chase place gate (Option A).

After 4h Reg arm + 30m Stoch confirm, block place while price is still
chasing: mid-pump (BUY into strength) or mid-dump (SELL into weakness), and also
block SELL into a hot pump (upside stretch / RSI hot) and BUY into a cold dump
(downside stretch / RSI cold).

Clear rules (near_extreme is soft note only — not a hard gate):
- Same-direction chase: pullback_ok OR rsi_cool_ok OR near_base_ok
- Adverse (ZETA/H-style): rsi_cool_ok OR near_base_ok only (bare pullback insufficient)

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
    adverse_atr_stretch: float | None = None,
    consecutive_bars: int = 3,
    volume_climax_mult: float = 2.0,
    rsi_length: int = 14,
    rsi_hot: float = 65.0,
    rsi_cold: float = 35.0,
    rsi_cool_buy_max: float = 50.0,
    rsi_cool_sell_min: float = 50.0,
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

    # Pump extension (from swing low) and dump extension (from swing high)
    stretch_up: float | None = None
    stretch_down: float | None = None
    if atr_v is not None:
        stretch_up = (close - swing_low) / atr_v
        stretch_down = (swing_high - close) / atr_v
    # Legacy "stretch" = chase in the trade direction (BUY pump / SELL dump)
    stretch = stretch_up if side == "BUY" else stretch_down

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
    # Adverse-direction chase: short into pump (near highs) / long into dump (near lows).
    # Adverse uses a lower stretch threshold than same-dir chase so SELL-into-pump /
    # BUY-into-dump flags earlier; same-dir atr_stretch stays for mid-impulse blocks.
    thr = float(atr_stretch)
    adv_thr = float(adverse_atr_stretch) if adverse_atr_stretch is not None else min(thr, 1.25)
    adverse_stretch = False
    rsi_extreme = False
    if side == "SELL":
        adverse_stretch = (
            stretch_up is not None
            and stretch_up >= adv_thr
            and (stretch_down is None or stretch_down < thr)
        )
        rsi_extreme = rsi is not None and rsi >= float(rsi_hot)
    else:
        near_lows = (
            stretch_down is not None
            and stretch_down >= adv_thr
            and (stretch_up is None or stretch_up < thr)
        )
        # Dump chase needs cold RSI too — otherwise healthy pump-pullbacks look "adverse"
        adverse_stretch = near_lows and rsi is not None and rsi <= float(rsi_cold)
        rsi_extreme = rsi is not None and rsi <= float(rsi_cold)
    extended = (
        extended_consec
        or extended_stretch
        or climax_ft
        or adverse_stretch
        or rsi_extreme
    )

    metrics: dict[str, float | int | bool | None] = {
        "atr": round(atr_v, 8) if atr_v is not None else None,
        "rsi": round(rsi, 2) if rsi is not None else None,
        "rsi_max": round(rsi_max, 2) if rsi_max is not None else None,
        "rsi_min": round(rsi_min, 2) if rsi_min is not None else None,
        "stretch": round(stretch, 3) if stretch is not None else None,
        "stretch_up": round(stretch_up, 3) if stretch_up is not None else None,
        "stretch_down": round(stretch_down, 3) if stretch_down is not None else None,
        "consecutive": consec,
        "climax_follow_through": climax_ft,
        "adverse_stretch": adverse_stretch,
        "adverse_atr_stretch": round(adv_thr, 3),
        "rsi_extreme": rsi_extreme,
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
    # Adverse chase (SELL into pump / BUY into dump) needs opposite cool geometry
    adverse_chase = bool(adverse_stretch or rsi_extreme)

    if atr_v is not None:
        if side == "BUY" and not adverse_chase:
            pull_from_high = (swing_high - close) / atr_v
            pullback_ok = pull_from_high >= float(pullback_atr)
            near_extreme_ok = (close - swing_low) <= float(near_extreme_atr) * atr_v
            if last_base is not None and float(last_base) > 0:
                # Approaching / below-ish Reg base from an extended pump
                near_base_ok = abs(close - float(last_base)) <= float(near_base_atr) * atr_v or (
                    close <= float(last_base) + float(near_base_atr) * atr_v
                    and close < swing_high - float(pullback_atr) * atr_v
                )
            metrics["pull_atr"] = round(pull_from_high, 3)
        elif side == "SELL" and not adverse_chase:
            bounce_from_low = (close - swing_low) / atr_v
            pullback_ok = bounce_from_low >= float(pullback_atr)
            near_extreme_ok = (swing_high - close) <= float(near_extreme_atr) * atr_v
            if last_base is not None and float(last_base) > 0:
                near_base_ok = abs(close - float(last_base)) <= float(near_base_atr) * atr_v or (
                    close >= float(last_base) - float(near_base_atr) * atr_v
                    and close > swing_low + float(pullback_atr) * atr_v
                )
            metrics["pull_atr"] = round(bounce_from_low, 3)
        elif side == "SELL" and adverse_chase:
            # Short into pump: need fade from highs (not "near high" = cleared)
            pull_from_high = (swing_high - close) / atr_v
            pullback_ok = pull_from_high >= float(pullback_atr)
            near_extreme_ok = (close - swing_low) <= float(near_extreme_atr) * atr_v
            if last_base is not None and float(last_base) > 0:
                near_base_ok = abs(close - float(last_base)) <= float(near_base_atr) * atr_v or (
                    close <= float(last_base) + float(near_base_atr) * atr_v
                    and close < swing_high - float(pullback_atr) * atr_v
                )
            metrics["pull_atr"] = round(pull_from_high, 3)
            notes.append("adverse_sell_into_pump")
        else:
            # BUY into dump: need bounce from lows
            bounce_from_low = (close - swing_low) / atr_v
            pullback_ok = bounce_from_low >= float(pullback_atr)
            near_extreme_ok = (swing_high - close) <= float(near_extreme_atr) * atr_v
            if last_base is not None and float(last_base) > 0:
                near_base_ok = abs(close - float(last_base)) <= float(near_base_atr) * atr_v or (
                    close >= float(last_base) - float(near_base_atr) * atr_v
                    and close > swing_low + float(pullback_atr) * atr_v
                )
            metrics["pull_atr"] = round(bounce_from_low, 3)
            notes.append("adverse_buy_into_dump")

    if rsi is not None:
        if side == "BUY" and not adverse_chase:
            rsi_cool_ok = (
                rsi_max is not None
                and rsi_max >= float(rsi_hot)
                and rsi <= float(rsi_cool_buy_max)
            )
        elif side == "SELL" and not adverse_chase:
            rsi_cool_ok = (
                rsi_min is not None
                and rsi_min <= float(rsi_cold)
                and rsi >= float(rsi_cool_sell_min)
            )
        elif side == "SELL" and adverse_chase:
            # Was hot; wait until RSI cools toward mid before shorting
            rsi_cool_ok = (
                rsi_max is not None
                and rsi_max >= float(rsi_hot)
                and rsi <= float(rsi_cool_buy_max)
            )
        else:
            # BUY into dump: was cold; wait RSI warm toward mid
            rsi_cool_ok = (
                rsi_min is not None
                and rsi_min <= float(rsi_cold)
                and rsi >= float(rsi_cool_sell_min)
            )

    if pullback_ok:
        notes.append("pullback_ok")
    if near_base_ok:
        notes.append("near_reg_base")
    if rsi_cool_ok:
        notes.append("rsi_cooled")
    if near_extreme_ok:
        notes.append("near_pullback_extreme")

    # Adverse (ZETA/H): near Reg base still clears (good pullbacks). Else need RSI cool
    # AND a real fade/bounce — bare pullback or lukewarm RSI alone is not enough.
    # Same-direction: pullback / RSI cool / near base all clear (near_extreme soft only).
    if adverse_chase:
        clear_signal = near_base_ok or (rsi_cool_ok and pullback_ok)
        if not clear_signal:
            notes.append("adverse_need_base_or_rsi_pullback")
    else:
        clear_signal = pullback_ok or near_base_ok or rsi_cool_ok

    metrics.update(
        {
            "pullback_ok": pullback_ok,
            "near_base_ok": near_base_ok,
            "rsi_cool_ok": rsi_cool_ok,
            "near_extreme_ok": near_extreme_ok,
            "clear_signal": clear_signal,
            "adverse_chase": adverse_chase,
        }
    )

    if clear_signal:
        cleared_notes = ["anti_chase_cleared"]
        if near_extreme_ok:
            cleared_notes.append("near_extreme_soft")
        return CoolDownResult(
            ok=True,
            reason="cool_down_ok",
            notes=tuple(dict.fromkeys(notes + cleared_notes)),
            metrics=metrics,
        )

    why = []
    if extended_consec:
        why.append(f"consecutive_bars={consec}")
    if extended_stretch and stretch is not None:
        why.append(f"atr_stretch={stretch:.2f}")
    if adverse_stretch:
        if side == "SELL" and stretch_up is not None:
            why.append(f"upside_stretch={stretch_up:.2f}")
        elif side == "BUY" and stretch_down is not None:
            why.append(f"downside_stretch={stretch_down:.2f}")
    if rsi_extreme and rsi is not None:
        why.append(f"rsi_extreme={rsi:.1f}")
    if climax_ft:
        why.append("volume_climax_follow_through")
    if adverse_chase and not (near_base_ok or (rsi_cool_ok and pullback_ok)):
        why.append("adverse_need_base_or_rsi_pullback")
    return CoolDownResult(
        ok=False,
        reason="waiting_cool_down",
        rejects=("anti_chase", "still_extended", *why),
        notes=tuple(dict.fromkeys(notes + why)),
        metrics=metrics,
    )
