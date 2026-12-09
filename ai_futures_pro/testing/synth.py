"""Synthetic OHLCV helpers for backtest / stress / walk-forward (no live feed)."""

from __future__ import annotations

import math
import random
from typing import Any


def synth_closes(
    n: int = 240,
    *,
    start: float = 100.0,
    drift: float = 0.0004,
    vol: float = 0.008,
    seed: int = 42,
) -> list[float]:
    rng = random.Random(seed)
    px = float(start)
    out: list[float] = []
    for _ in range(max(1, n)):
        shock = rng.gauss(drift, vol)
        px = max(0.01, px * (1.0 + shock))
        out.append(round(px, 8))
    return out


def closes_to_ohlcv(closes: list[float], *, seed: int = 7) -> list[dict[str, Any]]:
    rng = random.Random(seed)
    rows: list[dict[str, Any]] = []
    prev = closes[0] if closes else 100.0
    for i, c in enumerate(closes):
        open_px = prev
        high = max(open_px, c) * (1.0 + abs(rng.gauss(0, 0.001)))
        low = min(open_px, c) * (1.0 - abs(rng.gauss(0, 0.001)))
        vol = abs(rng.gauss(1000, 200))
        rows.append(
            {
                "i": i,
                "open": round(open_px, 8),
                "high": round(high, 8),
                "low": round(low, 8),
                "close": round(c, 8),
                "volume": round(vol, 4),
            }
        )
        prev = c
    return rows


def stress_closes(
    n: int = 200,
    *,
    start: float = 100.0,
    seed: int = 99,
) -> list[float]:
    """High volatility + rapid spikes / crashes for stress testing."""
    rng = random.Random(seed)
    px = float(start)
    out: list[float] = []
    for i in range(max(1, n)):
        # Baseline high vol
        shock = rng.gauss(0.0, 0.035)
        # Rapid moves every ~20 bars
        if i % 20 == 0:
            shock += rng.choice([-1, 1]) * rng.uniform(0.08, 0.18)
        # Occasional flash crash/spike
        if i % 47 == 0:
            shock += rng.choice([-1, 1]) * 0.25
        px = max(0.01, px * (1.0 + shock))
        out.append(round(px, 8))
    return out


def walk_forward_split(
    closes: list[float], *, train_frac: float = 0.7
) -> tuple[list[float], list[float]]:
    n = len(closes)
    cut = max(1, min(n - 1, int(n * train_frac)))
    return closes[:cut], closes[cut:]


def simple_trend_signal(closes: list[float], *, fast: int = 9, slow: int = 21) -> list[str]:
    """Tiny rule for backtest demos — not a profitability claim."""
    from ai_futures_pro.analysis.indicators import ema

    ef = ema(closes, fast)
    es = ema(closes, slow)
    out: list[str] = []
    for i in range(len(closes)):
        a, b = ef[i], es[i]
        if a is None or b is None:
            out.append("FLAT")
        elif a > b:
            out.append("LONG")
        elif a < b:
            out.append("SHORT")
        else:
            out.append("FLAT")
    return out


def simulate_strategy_pnl(
    closes: list[float],
    signals: list[str],
    *,
    fee_bps: float = 4.0,
    slip_bps: float = 2.0,
) -> dict[str, Any]:
    """Bar-close mark-to-market of a one-position trend rule (illustrative)."""
    equity = 300.0
    start = equity
    pos = "FLAT"
    entry = 0.0
    trades = 0
    wins = 0
    losses = 0
    pnls: list[float] = []
    curve = [equity]
    cost = (fee_bps + slip_bps) / 10_000.0

    for i in range(1, len(closes)):
        sig = signals[i - 1] if i - 1 < len(signals) else "FLAT"
        px = closes[i]
        # Exit / flip
        if pos != "FLAT" and sig != pos:
            raw = (px - entry) / entry if pos == "LONG" else (entry - px) / entry
            pnl = equity * 0.01 * raw - equity * cost  # 1% notional risk proxy
            equity += pnl
            pnls.append(pnl)
            trades += 1
            wins += 1 if pnl > 0 else 0
            losses += 1 if pnl <= 0 else 0
            pos = "FLAT"
        if pos == "FLAT" and sig in {"LONG", "SHORT"}:
            pos = sig
            entry = px * (1 + cost if sig == "LONG" else 1 - cost)
        curve.append(round(equity, 6))

    # Close leftover
    if pos != "FLAT" and closes:
        px = closes[-1]
        raw = (px - entry) / entry if pos == "LONG" else (entry - px) / entry
        pnl = start * 0.01 * raw - start * cost
        equity += pnl
        pnls.append(pnl)
        trades += 1
        wins += 1 if pnl > 0 else 0
        losses += 1 if pnl <= 0 else 0
        curve.append(round(equity, 6))

    peak = curve[0]
    max_dd = 0.0
    for e in curve:
        peak = max(peak, e)
        if peak > 0:
            max_dd = max(max_dd, (peak - e) / peak)

    net = equity - start
    return {
        "start_equity": start,
        "end_equity": round(equity, 6),
        "net_pnl": round(net, 6),
        "trades": trades,
        "wins": wins,
        "losses": losses,
        "win_rate_pct": round(100.0 * wins / trades, 2) if trades else 0.0,
        "max_drawdown_pct": round(100.0 * max_dd, 2),
        "profitability_promised": False,
        "note": "Illustrative simulation only — not a profitability promise",
    }
