"""Indicator analysis is off. The bot does not open trades from chart indicators.

Open trades keep the stop and target they already have.
"""

from __future__ import annotations

from dataclasses import dataclass

RR = 1.0


@dataclass
class Signal:
    symbol: str
    side: str  # LONG | SHORT | WAIT
    reason: str
    entry: float
    stop: float
    take: float
    sl_pct: float
    rr: float
    trend_15m: str
    trend_1h: str
    supertrend: float
    ema21: float
    ema50: float
    ema200: float
    atr: float
    vwap: float = 0.0
    size_scale: float = 1.0

    def as_dict(self) -> dict:
        return {
            "symbol": self.symbol,
            "side": self.side,
            "reason": self.reason,
            "entry": round(self.entry, 8),
            "stop": round(self.stop, 8),
            "take": round(self.take, 8),
            "sl_pct": round(self.sl_pct * 100, 3),
            "size_scale": round(self.size_scale, 4),
            "rr": self.rr,
            "trend_15m": self.trend_15m,
            "trend_1h": self.trend_1h,
            "supertrend": round(self.supertrend, 8),
            "ema21": round(self.ema21, 8),
            "ema50": round(self.ema50, 8),
            "ema200": round(self.ema200, 8),
            "atr": round(self.atr, 8),
            "vwap": round(self.vwap, 8),
        }


def levels_from_fill(side: str, fill: float, sl_pct: float) -> tuple[float, float]:
    """Rebuild the 1R stop and target from the actual fill price."""
    dist = fill * sl_pct
    if side == "LONG":
        return fill - dist, fill + dist
    return fill + dist, fill - dist


def fill_still_open(side: str, fill: float, stop: float, take: float) -> bool:
    """False when the fill is already through the planned stop or target."""
    if side == "LONG":
        return stop < fill < take
    return take < fill < stop


def analyze(
    symbol: str,
    bars_15m: list[dict],
    current_price: float | None = None,
    bars_1h: list[dict] | None = None,
) -> Signal:
    """No indicator signal. New trades stay off until a rule is chosen again."""
    price = float(current_price) if current_price and current_price > 0 else 0.0
    if not price and bars_15m:
        price = float(bars_15m[-1].get("close") or 0)
    return Signal(
        symbol=symbol,
        side="WAIT",
        reason="Indicator analysis is off.",
        entry=price,
        stop=0.0,
        take=0.0,
        sl_pct=0.0,
        rr=RR,
        trend_15m="—",
        trend_1h="—",
        supertrend=0.0,
        ema21=0.0,
        ema50=0.0,
        ema200=0.0,
        atr=0.0,
        vwap=0.0,
    )


def chart_overlays(bars: list[dict]) -> dict:
    return {}
