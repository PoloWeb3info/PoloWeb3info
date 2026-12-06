"""Fee Calculation Engine (Backend Engine B.9) — PRD §13 Fee and Net Profit."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from spot_ta_bot.modules.fee_net_profit import FeeNetProfitConfig, evaluate_fee_net_profit


@dataclass(frozen=True)
class FeeSchedule:
    maker_rate: float = 0.001  # 0.10%
    taker_rate: float = 0.001  # 0.10%
    discount_pct: float = 0.0
    # Spot simulation uses taker by default unless maker flag set


class FeeCalculationEngine:
    name = "Fee Calculation Engine"
    engine_id = "fee_engine"

    def __init__(self, schedule: FeeSchedule | None = None) -> None:
        self.schedule = schedule or FeeSchedule()

    def _cfg(self) -> FeeNetProfitConfig:
        return FeeNetProfitConfig(
            maker_rate=self.schedule.maker_rate,
            taker_rate=self.schedule.taker_rate,
            discount_pct=self.schedule.discount_pct,
        )

    def calc(self, notional_usdt: float, *, is_maker: bool = False) -> dict[str, Any]:
        cfg = self._cfg()
        rate = cfg.effective_rate(is_maker=is_maker)
        fee = abs(float(notional_usdt)) * rate
        return {
            "engine": self.engine_id,
            "ok": True,
            "section": "13_fee_and_net_profit_engine",
            "notional_usdt": float(notional_usdt),
            "is_maker": is_maker,
            "classification": "maker" if is_maker else "taker",
            "rate": rate,
            "actual_account_commission_rate": rate,
            "discount_pct": cfg.discount_pct,
            "fee_usdt": fee,
            "net_notional_usdt": abs(float(notional_usdt)) - fee,
            "round_trip_fee_usdt": fee * 2.0,
            "formula": "Net PnL = Gross PnL - Entry Fee - Exit Fee - Other Execution Costs",
        }

    def evaluate_entry(
        self,
        *,
        entry_price: float,
        exit_price: float,
        quantity: float,
        position_size_usdt: float | None = None,
        order_book: dict[str, Any] | None = None,
        is_maker: bool | None = None,
        order_style: str | None = None,
        cfg: FeeNetProfitConfig | None = None,
    ) -> dict[str, Any]:
        """Full §13 pre-entry net profitability evaluation."""
        result = evaluate_fee_net_profit(
            entry_price=entry_price,
            exit_price=exit_price,
            quantity=quantity,
            position_size_usdt=position_size_usdt,
            order_book=order_book,
            is_maker=is_maker,
            cfg=cfg or self._cfg(),
            order_style=order_style,
        )
        out = result.as_dict()
        out["engine"] = self.engine_id
        return out

    def status(self) -> dict[str, Any]:
        cfg = self._cfg()
        return {
            "ok": True,
            "engine": self.engine_id,
            "section": "13_fee_and_net_profit_engine",
            "maker_rate": self.schedule.maker_rate,
            "taker_rate": self.schedule.taker_rate,
            "discount_pct": self.schedule.discount_pct,
            "config": cfg.as_dict(),
            "hard_rule": "reject_insufficient_expected_net;not_positive_move_alone",
        }
