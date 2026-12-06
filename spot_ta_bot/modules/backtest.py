"""Backtesting engine (PRD §2 #11)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.analysis.engine import AnalysisEngine
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig
from spot_ta_bot.modules.analysis.regression import RegressionConfig
from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.market.engine import MarketEngine
from spot_ta_bot.modules.risk.engine import RiskEngine
from spot_ta_bot.modules.signals.engine import SignalEngine


def run_backtest(
    candles: list[dict[str, float]],
    *,
    symbol: str = "BTC/USDT",
    starting_capital: float = 100.0,
    indicator_cfg: IndicatorConfig | None = None,
    regression_cfg: RegressionConfig | None = None,
    min_confirmations: int = 3,
) -> dict[str, Any]:
    if len(candles) < 80:
        return {"ok": False, "reason": "need_at_least_80_candles"}

    analysis = AnalysisEngine(indicator_cfg, regression_cfg)
    market_eng = MarketEngine()
    signals = SignalEngine(indicator_cfg, min_confirmations=min_confirmations)
    risk = RiskEngine(starting_capital)
    ex = ExecutionEngine(starting_capital_usdt=starting_capital, trading_mode="backtest")

    for i in range(60, len(candles)):
        window = candles[: i + 1]
        px = window[-1]["close"]
        # synthetic thin order book from close
        ob = {
            "mid": px,
            "best_bid": px * 0.9999,
            "best_ask": px * 1.0001,
            "spread_bps": 2.0,
        }
        a = analysis.evaluate(symbol, window)
        m = market_eng.evaluate(symbol, candles=window, order_book=ob, ticker={"last": px})
        sig = signals.generate(symbol=symbol, analysis=a, market=m)
        rd = risk.check(equity_usdt=ex.portfolio.equity_usdt, signal=sig)
        if not rd.allow and ex.portfolio.position is not None:
            # still manage exits
            ex.manage_exits(px)
        else:
            ex.execute(sig, rd, price=px)

    # force flat at end for realized stats
    if ex.portfolio.position is not None:
        ex._close(candles[-1]["close"], reason="backtest_eod")

    eq = ex.portfolio.equity_usdt
    pnl = eq - starting_capital
    wins = [f for f in ex.portfolio.fills if f.get("side") == "sell" and (f.get("pnl") or 0) > 0]
    losses = [f for f in ex.portfolio.fills if f.get("side") == "sell" and (f.get("pnl") or 0) <= 0]
    sells = [f for f in ex.portfolio.fills if f.get("side") == "sell"]
    avg_win = sum(f["pnl"] for f in wins) / len(wins) if wins else 0.0
    avg_loss = sum(f["pnl"] for f in losses) / len(losses) if losses else 0.0
    win_rate = len(wins) / len(sells) if sells else 0.0
    expectancy = win_rate * avg_win + (1 - win_rate) * avg_loss if sells else None

    return {
        "ok": True,
        "symbol": symbol,
        "bars": len(candles),
        "starting_capital_usdt": starting_capital,
        "ending_equity_usdt": round(eq, 4),
        "realized_pnl_usdt": round(ex.portfolio.realized_pnl_usdt, 4),
        "fees_usdt": round(ex.portfolio.fees_usdt, 4),
        "net_pnl_usdt": round(pnl, 4),
        "fills": len(ex.portfolio.fills),
        "round_trips": len(sells),
        "win_rate": round(win_rate, 4),
        "net_expectancy_usdt": None if expectancy is None else round(expectancy, 6),
    }
