"""Multi-pair: never close a position with another symbol's mark price."""

from __future__ import annotations

from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.risk.engine import RiskDecision
from spot_ta_bot.modules.signals.engine import TradeSignal


def test_manage_exits_ignores_other_symbol_price() -> None:
    ex = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    signal = TradeSignal(
        action="buy",
        symbol="RAY/USDT",
        confidence=0.8,
        reasons=("test",),
        allow_trade=True,
        confirmations=("test",),
        required_confirmations=1,
    )
    risk = RiskDecision(
        allow=True,
        reason="ok",
        equity_usdt=100.0,
        starting_capital_usdt=100.0,
        drawdown_pct=0.0,
        position_size_usdt=20.0,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
    )
    bought = ex.execute(signal, risk, price=1.2451)
    assert bought.get("executed") is True
    assert ex.portfolio.position is not None

    # Wrong-symbol print must NOT stop out RAY.
    assert ex.manage_exits(0.08975, symbol="XRP/USDT") is None
    assert ex.portfolio.position is not None

    # Matching symbol at true stop should close at stop level.
    stop = float(ex.portfolio.position.stop_px)
    closed = ex.manage_exits(stop * 0.999, symbol="RAY/USDT")
    assert closed and closed.get("executed") is True
    assert closed["fill"]["price"] == stop
    assert ex.portfolio.position is None
