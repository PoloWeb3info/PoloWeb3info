"""PRD §13 — Fee and Net Profit Engine configuration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

REQUIRED_DATA: tuple[str, ...] = (
    "actual_account_commission_rate",
    "maker_taker_classification",
    "applicable_discounts",
    "entry_fee",
    "exit_fee",
    "spread",
    "slippage",
    "commission_asset_conversion",
)

DATA_LABELS: dict[str, str] = {
    "actual_account_commission_rate": "Actual account commission rate",
    "maker_taker_classification": "Maker/Taker classification",
    "applicable_discounts": "Applicable discounts",
    "entry_fee": "Entry fee",
    "exit_fee": "Exit fee",
    "spread": "Spread",
    "slippage": "Slippage",
    "commission_asset_conversion": "Commission asset conversion",
}


@dataclass
class FeeNetProfitConfig:
    maker_rate: float = 0.001  # 0.10% Binance spot default (pre-discount)
    taker_rate: float = 0.001
    discount_pct: float = 0.0  # e.g. BNB discount 25 → 0.25 stored as 25
    prefer_maker: bool = True  # post-only / limit preferred → maker when possible
    slippage_bps_one_way: float = 5.0
    default_spread_bps: float = 1.0
    commission_asset: str = "USDT"
    commission_asset_rate_to_usdt: float = 1.0  # conversion if fee paid in other asset
    min_net_to_cost_ratio: float = 3.0  # Expected Net ≥ 3× total transaction cost
    min_position_usdt: float = 5.0

    def normalized(self) -> "FeeNetProfitConfig":
        return FeeNetProfitConfig(
            maker_rate=max(0.0, float(self.maker_rate)),
            taker_rate=max(0.0, float(self.taker_rate)),
            discount_pct=min(100.0, max(0.0, float(self.discount_pct))),
            prefer_maker=bool(self.prefer_maker),
            slippage_bps_one_way=max(0.0, float(self.slippage_bps_one_way)),
            default_spread_bps=max(0.0, float(self.default_spread_bps)),
            commission_asset=str(self.commission_asset or "USDT"),
            commission_asset_rate_to_usdt=max(0.0, float(self.commission_asset_rate_to_usdt) or 1.0),
            min_net_to_cost_ratio=max(1.0, float(self.min_net_to_cost_ratio)),
            min_position_usdt=max(0.0, float(self.min_position_usdt)),
        )

    def effective_rate(self, *, is_maker: bool) -> float:
        base = self.maker_rate if is_maker else self.taker_rate
        return base * (1.0 - self.discount_pct / 100.0)

    def as_dict(self) -> dict[str, Any]:
        c = self.normalized()
        return {
            "maker_rate": c.maker_rate,
            "taker_rate": c.taker_rate,
            "discount_pct": c.discount_pct,
            "prefer_maker": c.prefer_maker,
            "effective_maker_rate": c.effective_rate(is_maker=True),
            "effective_taker_rate": c.effective_rate(is_maker=False),
            "slippage_bps_one_way": c.slippage_bps_one_way,
            "default_spread_bps": c.default_spread_bps,
            "commission_asset": c.commission_asset,
            "commission_asset_rate_to_usdt": c.commission_asset_rate_to_usdt,
            "min_net_to_cost_ratio": c.min_net_to_cost_ratio,
            "min_position_usdt": c.min_position_usdt,
            "required_data": [
                {"id": d, "label": DATA_LABELS.get(d, d)} for d in REQUIRED_DATA
            ],
            "formula": "Net PnL = Gross PnL - Entry Fee - Exit Fee - Other Execution Costs",
            "initial_rule": "Expected Net Profit >= 3x estimated total transaction cost",
        }
