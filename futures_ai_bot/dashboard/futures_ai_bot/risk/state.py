"""Account risk state for Cross-margin capital protection."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class AccountRiskState:
    """Mutable paper/live book snapshot used by entry risk gates.

    Equity figures should be **trading equity** (exclude deposits when measuring DD).
    """

    wallet_balance_usdt: float = 100.0
    available_balance_usdt: float = 100.0
    equity_usdt: float = 100.0
    peak_equity_usdt: float = 100.0
    open_positions: int = 0
    open_notional_usdt: float = 0.0
    open_margin_usdt: float = 0.0
    daily_realized_pnl_usdt: float = 0.0
    weekly_realized_pnl_usdt: float = 0.0
    consecutive_losses: int = 0
    cooldown_until_ts: float | None = None
    # Optional Cross liquidation proximity: fraction of price move to liq (0..1).
    # None = unknown / skip buffer check.
    min_liq_distance_frac: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def drawdown_pct(self) -> float:
        peak = float(self.peak_equity_usdt)
        if peak <= 0:
            return 0.0
        dd = (peak - float(self.equity_usdt)) / peak * 100.0
        return max(0.0, dd)

    def daily_loss_pct(self) -> float:
        """Negative PnL as % of peak/wallet baseline (positive number means loss)."""
        base = max(float(self.peak_equity_usdt), float(self.wallet_balance_usdt), 1e-9)
        pnl = float(self.daily_realized_pnl_usdt)
        if pnl >= 0:
            return 0.0
        return abs(pnl) / base * 100.0

    def weekly_loss_pct(self) -> float:
        base = max(float(self.peak_equity_usdt), float(self.wallet_balance_usdt), 1e-9)
        pnl = float(self.weekly_realized_pnl_usdt)
        if pnl >= 0:
            return 0.0
        return abs(pnl) / base * 100.0

    def note_equity(self, equity_usdt: float) -> None:
        self.equity_usdt = float(equity_usdt)
        if self.equity_usdt > self.peak_equity_usdt:
            self.peak_equity_usdt = self.equity_usdt

    def as_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["drawdown_pct"] = self.drawdown_pct()
        d["daily_loss_pct"] = self.daily_loss_pct()
        d["weekly_loss_pct"] = self.weekly_loss_pct()
        return d
