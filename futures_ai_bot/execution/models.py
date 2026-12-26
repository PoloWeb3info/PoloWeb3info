"""Paper/live shared trade models."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

Side = Literal["BUY", "SELL"]
ExitReason = Literal[
    "tp",
    "sl",
    "manual",
    "flatten_unprotected",
    "funding_stop",
    "signal_flip",
]


@dataclass
class ProtectiveOrder:
    """Simulated Binance-style conditional algo order (SL/TP)."""

    algo_id: str
    symbol: str
    side: Side  # close side (SELL to exit long, BUY to exit short)
    algo_type: str = "CONDITIONAL"
    order_type: str = "STOP_MARKET"  # STOP_MARKET | TAKE_PROFIT_MARKET
    trigger_price: float = 0.0
    working: bool = True

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class PaperPosition:
    position_id: str
    symbol: str
    side: Side
    quantity: float
    entry_price: float
    leverage: int
    margin_usdt: float
    notional_usdt: float
    opened_at: float
    structure_type: str = "unknown"  # bos_cont|choch_shift|unknown
    score: float = 0.0
    stop_loss: ProtectiveOrder | None = None
    take_profit: ProtectiveOrder | None = None
    fees_paid_usdt: float = 0.0
    funding_paid_usdt: float = 0.0
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def protected(self) -> bool:
        return self.stop_loss is not None and self.stop_loss.working

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        return d


@dataclass
class ClosedTrade:
    position_id: str
    symbol: str
    side: Side
    quantity: float
    entry_price: float
    exit_price: float
    leverage: int
    margin_usdt: float
    notional_usdt: float
    opened_at: float
    closed_at: float
    exit_reason: ExitReason
    gross_pnl_usdt: float
    fees_usdt: float
    funding_usdt: float
    net_pnl_usdt: float
    structure_type: str = "unknown"
    score: float = 0.0
    win: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)
