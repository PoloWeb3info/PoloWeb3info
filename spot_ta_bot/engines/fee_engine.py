"""Fee Calculation Engine (Backend Engine B.9)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class FeeSchedule:
    maker_rate: float = 0.001  # 0.10%
    taker_rate: float = 0.001  # 0.10%
    # Spot simulation uses taker by default unless maker flag set


class FeeCalculationEngine:
    name = "Fee Calculation Engine"
    engine_id = "fee_engine"

    def __init__(self, schedule: FeeSchedule | None = None) -> None:
        self.schedule = schedule or FeeSchedule()

    def calc(self, notional_usdt: float, *, is_maker: bool = False) -> dict[str, Any]:
        rate = self.schedule.maker_rate if is_maker else self.schedule.taker_rate
        fee = abs(float(notional_usdt)) * rate
        return {
            "engine": self.engine_id,
            "ok": True,
            "notional_usdt": float(notional_usdt),
            "is_maker": is_maker,
            "rate": rate,
            "fee_usdt": fee,
            "net_notional_usdt": abs(float(notional_usdt)) - fee,
            "round_trip_fee_usdt": fee * 2.0,  # buy+sell estimate at same notional
        }
