"""Smart trend-pullback place engine (lean replacement for stacked VBR gates).

Design goals (evidence from live bleed + over-filtering):
- One bias TF (15m sticky structure) — not 15m∧30m veto stack
- Enter on pullback to EMA / last swing — never tip-chase break candles
- One confirm TF (1m strong body) = signal AND place (same flag)
- Tiny anti-tip RSI check on 15m close only (no extra 5m gate mountain)
- Fixed risk left to hub controls (SL%/TP%)

No profitability promise — fewer, cleaner attempts beat gate spaghetti.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal, Sequence

from futures_ai_bot.analysis.breakout_retest import _t_sec, ema_last
from futures_ai_bot.analysis.mtf_trend import tf_trend
from futures_ai_bot.analysis.vbr_1m_entry import find_strong_candle, is_strong_candle

Side = Literal["BUY", "SELL"]


@dataclass(frozen=True)
class SmartSetup:
    ok: bool
    side: Side | None
    reason: str
    score: float = 0.0
    rejects: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    level_px: float | None = None
    level_kind: str | None = None
    confirm_time: int | None = None
    signal_id: str | None = None
    bias: str | None = None
    structure: str | None = None
    ema: float | None = None
    mark: float | None = None
    dist_pct: float | None = None
    pull_atr: float | None = None
    rsi: float | None = None
    markers: tuple[dict[str, Any], ...] = ()

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["markers"] = list(self.markers)
        d["rejects"] = list(self.rejects)
        d["notes"] = list(self.notes)
        return d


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


def _rsi(closes: list[float], length: int = 14) -> float | None:
    if len(closes) < length + 1:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(-length, 0):
        d = closes[i] - closes[i - 1]
        if d >= 0:
            gains += d
        else:
            losses -= d
    if losses <= 1e-12:
        return 100.0
    rs = gains / losses
    return 100.0 - (100.0 / (1.0 + rs))


def _swing_level(bars: list[dict[str, Any]], *, side: Side, lookback: int = 20) -> float | None:
    """BUY pulls to recent swing low; SELL to recent swing high."""
    window = bars[-max(5, lookback) :]
    if not window:
        return None
    if side == "BUY":
        lo = min(float(b.get("low") or 0) for b in window)
        return lo if lo > 0 else None
    hi = max(float(b.get("high") or 0) for b in window)
    return hi if hi > 0 else None


def evaluate_smart_pullback(
    *,
    candles_trend: Sequence[dict[str, Any]] | None,
    candles_1m: Sequence[dict[str, Any]] | None,
    trend_tf: str = "15m",
    ema_len: int = 21,
    pivot_n: int = 3,
    min_break_pct: float = 0.15,
    zone_pct: float = 0.55,
    min_pull_atr: float = 0.30,
    swing_lookback: int = 16,
    min_body_frac: float = 0.50,
    signal_max_age_sec: float = 90.0,
    rsi_hot: float = 72.0,
    rsi_cold: float = 28.0,
    now_ts: float | None = None,
) -> SmartSetup:
    """Return a place-ready setup or a clear wait reason (single path)."""
    import time as _time

    now = float(now_ts if now_ts is not None else _time.time())
    trend_bars = _closed(candles_trend)
    if len(trend_bars) < max(40, ema_len + 5):
        return SmartSetup(
            ok=False,
            side=None,
            reason="smart_warming",
            rejects=("need_trend_candles",),
        )

    tr = tf_trend(
        list(candles_trend or []),
        timeframe=trend_tf,
        mode="structure",
        ema_len=max(20, int(ema_len)),
        slope_bars=5,
        pivot_n=max(2, int(pivot_n)),
        min_break_pct=float(min_break_pct),
    )
    if tr.bias not in {"bullish", "bearish"}:
        return SmartSetup(
            ok=False,
            side=None,
            reason="smart_waiting_trend",
            rejects=("trend_neutral",),
            bias=tr.bias,
            structure=tr.structure,
            notes=("need_15m_hh_hl_or_ll_lh",),
        )

    side: Side = "BUY" if tr.bias == "bullish" else "SELL"
    closes = [float(b.get("close") or 0) for b in trend_bars if float(b.get("close") or 0) > 0]
    mark = float(closes[-1]) if closes else 0.0
    ema = ema_last(closes, max(5, int(ema_len)))
    atr = _atr(trend_bars, 14)
    swing = _swing_level(trend_bars, side=side, lookback=int(swing_lookback))
    # Magnet = blend EMA + swing (whichever is closer to mark wins as level)
    candidates = [px for px in (ema, swing) if px is not None and float(px) > 0]
    if not candidates or mark <= 0:
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_need_level",
            rejects=("need_ema_or_swing",),
            bias=tr.bias,
            structure=tr.structure,
            mark=mark,
            ema=ema,
        )
    level = min(candidates, key=lambda px: abs(float(px) - mark))
    level_kind = "ema" if ema is not None and abs(float(level) - float(ema)) < 1e-12 else "swing"
    dist_pct = abs(mark - float(level)) / float(level) * 100.0
    zone = max(0.15, float(zone_pct))

    # Tip geometry on 15m
    look = trend_bars[-max(8, int(swing_lookback)) :]
    hi = max(float(b.get("high") or 0) for b in look)
    lo = min(float(b.get("low") or 0) for b in look)
    pull_atr = None
    if atr and atr > 0:
        if side == "BUY":
            pull_atr = (hi - mark) / atr
        else:
            pull_atr = (mark - lo) / atr

    rsi = _rsi(closes, 14)
    notes: list[str] = [
        "smart_pullback",
        f"bias={tr.bias}",
        f"structure={tr.structure or '-'}",
        f"level={level_kind}",
    ]

    if dist_pct > zone:
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_waiting_pullback",
            rejects=("waiting_pullback_to_ema_swing", f"dist_pct={dist_pct:.3f}"),
            notes=tuple(notes),
            level_px=float(level),
            level_kind=level_kind,
            bias=tr.bias,
            structure=tr.structure,
            ema=ema,
            mark=mark,
            dist_pct=round(dist_pct, 4),
            pull_atr=round(pull_atr, 3) if pull_atr is not None else None,
            rsi=round(rsi, 2) if rsi is not None else None,
        )

    if pull_atr is not None and pull_atr < float(min_pull_atr):
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_waiting_dip",
            rejects=("need_min_pullback_atr", f"pull_atr={pull_atr:.2f}"),
            notes=tuple(notes),
            level_px=float(level),
            level_kind=level_kind,
            bias=tr.bias,
            structure=tr.structure,
            ema=ema,
            mark=mark,
            dist_pct=round(dist_pct, 4),
            pull_atr=round(pull_atr, 3),
            rsi=round(rsi, 2) if rsi is not None else None,
        )

    # Soft RSI tip block (15m — no extra REST)
    if side == "BUY" and rsi is not None and rsi >= float(rsi_hot):
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_rsi_hot",
            rejects=("rsi_hot_no_buy_tip",),
            notes=tuple(notes),
            level_px=float(level),
            level_kind=level_kind,
            bias=tr.bias,
            structure=tr.structure,
            ema=ema,
            mark=mark,
            dist_pct=round(dist_pct, 4),
            pull_atr=round(pull_atr, 3) if pull_atr is not None else None,
            rsi=round(rsi, 2),
        )
    if side == "SELL" and rsi is not None and rsi <= float(rsi_cold):
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_rsi_cold",
            rejects=("rsi_cold_no_sell_tip",),
            notes=tuple(notes),
            level_px=float(level),
            level_kind=level_kind,
            bias=tr.bias,
            structure=tr.structure,
            ema=ema,
            mark=mark,
            dist_pct=round(dist_pct, 4),
            pull_atr=round(pull_atr, 3) if pull_atr is not None else None,
            rsi=round(rsi, 2),
        )

    # 1m confirm = place window
    bars_1m = list(candles_1m or [])
    if len(bars_1m) < 3:
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_waiting_1m",
            rejects=("need_1m_candles",),
            notes=tuple(notes),
            level_px=float(level),
            level_kind=level_kind,
            bias=tr.bias,
            structure=tr.structure,
            ema=ema,
            mark=mark,
            dist_pct=round(dist_pct, 4),
            pull_atr=round(pull_atr, 3) if pull_atr is not None else None,
            rsi=round(rsi, 2) if rsi is not None else None,
        )

    after_ts = _t_sec(trend_bars[-3].get("open_time")) if len(trend_bars) >= 3 else 0
    hit = find_strong_candle(
        bars_1m,
        side=side,
        after_ts=after_ts,
        min_body_frac=float(min_body_frac),
        lookback=4,
    )
    # Prefer forming/latest bar if strong
    last = bars_1m[-1]
    if hit is None and is_strong_candle(last, side=side, min_body_frac=float(min_body_frac)):
        hit = {
            "time": _t_sec(last.get("open_time")),
            "close": float(last.get("close") or 0),
        }
    if hit is None:
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_waiting_1m_strong",
            rejects=("waiting_1m_strong_candle",),
            notes=tuple(notes + ["in_zone"]),
            level_px=float(level),
            level_kind=level_kind,
            bias=tr.bias,
            structure=tr.structure,
            ema=ema,
            mark=mark,
            dist_pct=round(dist_pct, 4),
            pull_atr=round(pull_atr, 3) if pull_atr is not None else None,
            rsi=round(rsi, 2) if rsi is not None else None,
        )

    confirm_t = int(hit["time"])
    age = now - float(confirm_t)
    if age > max(15.0, float(signal_max_age_sec)):
        return SmartSetup(
            ok=False,
            side=side,
            reason="smart_1m_expired",
            rejects=("signal_1m_expired", f"age_sec={int(age)}"),
            notes=tuple(notes),
            level_px=float(level),
            level_kind=level_kind,
            bias=tr.bias,
            structure=tr.structure,
            ema=ema,
            mark=mark,
            dist_pct=round(dist_pct, 4),
            pull_atr=round(pull_atr, 3) if pull_atr is not None else None,
            rsi=round(rsi, 2) if rsi is not None else None,
            confirm_time=confirm_t,
        )

    level_t = _t_sec(trend_bars[-1].get("open_time"))
    sid = f"{side}:smart:{level_t}:1m:{confirm_t}"
    markers = (
        {
            "time": level_t,
            "price": float(level),
            "position": "belowBar" if side == "BUY" else "aboveBar",
            "color": "#61afef",
            "shape": "circle",
            "text": level_kind.upper(),
            "kind": "smart",
            "side": side,
        },
        {
            "time": confirm_t,
            "price": float(level),
            "position": "belowBar" if side == "BUY" else "aboveBar",
            "color": "#3ecf8e" if side == "BUY" else "#f07178",
            "shape": "arrowUp" if side == "BUY" else "arrowDown",
            "text": "1m",
            "kind": "smart",
            "side": side,
        },
    )
    score = 86.0
    if pull_atr is not None and pull_atr >= 0.6:
        score += 2.0
    if dist_pct <= zone * 0.5:
        score += 2.0
    return SmartSetup(
        ok=True,
        side=side,
        reason="smart_pullback_1m",
        score=round(min(96.0, score), 1),
        rejects=(),
        notes=tuple(notes + ["place_ready", "signal_eq_place", f"age_sec={int(max(0, age))}"]),
        level_px=float(level),
        level_kind=level_kind,
        confirm_time=confirm_t,
        signal_id=sid,
        bias=tr.bias,
        structure=tr.structure,
        ema=ema,
        mark=mark,
        dist_pct=round(dist_pct, 4),
        pull_atr=round(pull_atr, 3) if pull_atr is not None else None,
        rsi=round(rsi, 2) if rsi is not None else None,
        markers=markers,
    )
