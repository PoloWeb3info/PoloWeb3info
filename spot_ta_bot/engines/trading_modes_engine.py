"""Backend engine wrapper — PRD §14 trading modes."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.trading_modes import TradingModesConfig, TradingModesEngine


class TradingModesBackendEngine:
    id = "trading_modes_engine"
    title = "Paper Trading and Backtesting Modes Engine"

    def __init__(self, cfg: TradingModesConfig | None = None) -> None:
        self.cfg = cfg or TradingModesConfig()
        self._eng = TradingModesEngine(self.cfg)

    def evaluate(self, *, requested_mode: str, last_backtest: dict[str, Any] | None = None) -> dict[str, Any]:
        return self._eng.snapshot(requested_mode=requested_mode, last_backtest=last_backtest)

    def ensure_paper_tracking(self, *, trading_mode: str) -> None:
        self._eng.ensure_paper_tracking(trading_mode=trading_mode)

    def record_simulated_trades(self, n: int) -> None:
        self._eng.record_simulated_trades(n)
