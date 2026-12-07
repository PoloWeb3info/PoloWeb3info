"""Position sizing for small-equity USDT-M Cross accounts.

Style: ~$3 margin × 10x leverage → ~$30 notional.
Quantity must still be rounded to exchange filters in a later step.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from futures_ai_bot.config.settings import FuturesSettings


@dataclass(frozen=True)
class PositionSizePlan:
    margin_usdt: float
    leverage: int
    notional_usdt: float
    margin_type: str
    ok: bool
    reason: str
    quantity: float | None = None  # notional / mark_price when mark known (pre-filter)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def plan_position_size(
    settings: FuturesSettings,
    *,
    mark_price: float | None = None,
    min_notional: float = 5.0,
) -> PositionSizePlan:
    """Compute intended margin/notional under locked caps.

    ``mark_price`` is reserved for later qty conversion (Step 5/6).
    ``min_notional`` mirrors common Binance MIN_NOTIONAL floors (~$5).
    """
    if settings.margin_per_trade_usdt <= 0:
        return PositionSizePlan(
            margin_usdt=0.0,
            leverage=settings.default_leverage,
            notional_usdt=0.0,
            margin_type=settings.margin_type,
            ok=False,
            reason="margin_non_positive",
        )
    if settings.default_leverage < 1 or settings.default_leverage > settings.max_leverage:
        return PositionSizePlan(
            margin_usdt=float(settings.margin_per_trade_usdt),
            leverage=settings.default_leverage,
            notional_usdt=0.0,
            margin_type=settings.margin_type,
            ok=False,
            reason="leverage_out_of_bounds",
        )

    notional = float(settings.notional_usdt())
    if notional > float(settings.max_position_notional_usdt) + 1e-9:
        return PositionSizePlan(
            margin_usdt=float(settings.margin_per_trade_usdt),
            leverage=settings.default_leverage,
            notional_usdt=notional,
            margin_type=settings.margin_type,
            ok=False,
            reason="notional_exceeds_cap",
        )
    if notional + 1e-9 < float(min_notional):
        return PositionSizePlan(
            margin_usdt=float(settings.margin_per_trade_usdt),
            leverage=settings.default_leverage,
            notional_usdt=notional,
            margin_type=settings.margin_type,
            ok=False,
            reason=f"notional_below_exchange_floor:{min_notional}",
        )
    if mark_price is not None and mark_price <= 0:
        return PositionSizePlan(
            margin_usdt=float(settings.margin_per_trade_usdt),
            leverage=settings.default_leverage,
            notional_usdt=notional,
            margin_type=settings.margin_type,
            ok=False,
            reason="invalid_mark_price",
        )

    qty: float | None = None
    if mark_price is not None and mark_price > 0:
        qty = notional / float(mark_price)

    return PositionSizePlan(
        margin_usdt=float(settings.margin_per_trade_usdt),
        leverage=int(settings.default_leverage),
        notional_usdt=notional,
        margin_type=settings.margin_type,
        ok=True,
        reason="ok",
        quantity=qty,
    )
