"""Orchestrator — PRD §1 architecture + §2 main requirements."""

from __future__ import annotations

import logging
import time
from typing import Any

from spot_ta_bot.config import SystemConfig, load_config
from spot_ta_bot.market_data import BinancePublicClient
from spot_ta_bot.modules.analysis import AnalysisEngine
from spot_ta_bot.modules.analytics import AnalyticsEngine
from spot_ta_bot.modules.backtest import run_backtest
from spot_ta_bot.modules.execution import ExecutionEngine
from spot_ta_bot.modules.market import MarketEngine
from spot_ta_bot.modules.risk import RiskEngine
from spot_ta_bot.modules.signals import SignalEngine
from spot_ta_bot.modules.strategy_controls import load_controls
from spot_ta_bot.security import security_state
from spot_ta_bot.status_io import write_status

logger = logging.getLogger(__name__)


class SpotTABot:
    def __init__(self, cfg: SystemConfig | None = None) -> None:
        self.cfg = cfg or load_config()
        self.cfg.validate()
        self.client = BinancePublicClient()
        self.analysis = AnalysisEngine(self.cfg.indicator, self.cfg.regression)
        self.market = MarketEngine()
        self.signals = SignalEngine(self.cfg.indicator, min_confirmations=self.cfg.min_confirmations)
        self.risk = RiskEngine(
            self.cfg.starting_capital_usdt,
            stop_loss_pct=self.cfg.stop_loss_pct,
            take_profit_pct=self.cfg.take_profit_pct,
            risk_per_trade_pct=self.cfg.risk_per_trade_pct,
            max_position_frac=self.cfg.max_position_frac,
        )
        mode = self.cfg.trading_mode
        if mode == "live":
            # Force paper ledger even if mode says live — live orders blocked by security.
            logger.warning("trading_mode=live requested but live orders gated by PRD §2 #15")
        self.execution = ExecutionEngine(
            starting_capital_usdt=self.cfg.starting_capital_usdt,
            trading_mode=mode if mode != "live" else "simulation",
        )
        self._requested_mode = mode
        self.analytics = AnalyticsEngine()
        self.cycle = 0
        self.running = False
        self.last_backtest: dict[str, Any] | None = None
        self.last_error: str = ""

    def _fetch_market(self) -> tuple[list[dict[str, float]], dict, dict]:
        candles = self.client.fetch_klines(
            self.cfg.symbol, interval=self.cfg.kline_interval, limit=self.cfg.kline_limit
        )
        ticker = self.client.fetch_ticker(self.cfg.symbol)
        book = self.client.fetch_order_book(self.cfg.symbol, limit=20)
        return candles, ticker, book

    def maybe_backtest(self, candles: list[dict[str, float]]) -> None:
        ctrl = load_controls()
        if not (self.cfg.run_backtest_on_start and ctrl.backtest_enabled):
            return
        if self.last_backtest is not None:
            return
        try:
            self.last_backtest = run_backtest(
                candles,
                symbol=self.cfg.symbol,
                starting_capital=self.cfg.starting_capital_usdt,
                indicator_cfg=self.cfg.indicator,
                regression_cfg=self.cfg.regression,
                min_confirmations=self.cfg.min_confirmations,
            )
        except Exception as exc:  # noqa: BLE001
            self.last_backtest = {"ok": False, "reason": str(exc)}

    def tick(self) -> dict[str, Any]:
        self.cycle += 1
        ctrl = load_controls()
        sec = security_state()
        try:
            candles, ticker, book = self._fetch_market()
            self.last_error = ""
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            status = {
                "project": self.cfg.project_name,
                "prd_section": 2,
                "running": self.running,
                "exchange": self.cfg.exchange,
                "market_type": self.cfg.market_type,
                "trading_mode": self._requested_mode,
                "symbol": self.cfg.symbol,
                "cycle": self.cycle,
                "spot_only": True,
                "simulation_capital_usdt": self.cfg.starting_capital_usdt,
                "capital": {
                    "starting_usdt": self.cfg.starting_capital_usdt,
                    "equity_usdt": self.execution.portfolio.equity_usdt,
                    "quote_usdt": self.execution.portfolio.quote_usdt,
                },
                "signal": {"action": "hold", "allow_trade": False, "reasons": ["market_data_error"]},
                "error": self.last_error,
                "api_monitor": self.client.monitor.as_dict(),
                "security": {
                    "live_orders_allowed": sec.live_orders_allowed,
                    "reason": sec.reason,
                    "legal_requirements_verified": sec.legal_requirements_verified,
                    "live_trading_enabled_flag": sec.live_trading_enabled_flag,
                },
                "strategy_controls": ctrl.as_dict(),
                "modules": list(self.cfg.modules),
            }
            write_status(self.cfg.status_path, status)
            return status

        self.maybe_backtest(candles)
        price = float(ticker.get("last") or book.get("mid") or 0)
        analysis = self.analysis.evaluate(self.cfg.symbol, candles)
        market = self.market.evaluate(
            self.cfg.symbol, candles=candles, order_book=book, ticker=ticker
        )
        strategy_on = ctrl.master_enabled and ctrl.signal_strategy_enabled
        signal = self.signals.generate(
            symbol=self.cfg.symbol,
            analysis=analysis,
            market=market,
            strategy_enabled=strategy_on,
        )
        risk = self.risk.check(equity_usdt=self.execution.portfolio.equity_usdt, signal=signal)

        # SL/TP always checked; entries only if auto_execute + paper enabled
        if ctrl.sl_tp_enabled:
            self.execution.manage_exits(price)

        exec_result: dict[str, Any]
        if not ctrl.master_enabled:
            exec_result = {"executed": False, "reason": "master_disabled"}
        elif self._requested_mode == "live" or not ctrl.paper_trading_enabled:
            # live remains disabled; if paper disabled too, no execution
            if self._requested_mode == "live":
                exec_result = {
                    "executed": False,
                    "reason": f"live_blocked:{sec.reason}",
                    "security": sec.reason,
                }
            elif not ctrl.auto_execute_enabled:
                exec_result = {"executed": False, "reason": "auto_execute_disabled"}
            else:
                exec_result = {"executed": False, "reason": "paper_trading_disabled"}
        elif not ctrl.auto_execute_enabled:
            exec_result = {"executed": False, "reason": "auto_execute_disabled", "signal": signal.action}
        else:
            exec_result = self.execution.execute(signal, risk, price=price)

        self.execution.mark(price)
        perf = self.analytics.snapshot(self.execution.portfolio)
        perf["recent_fills"] = list(self.execution.portfolio.fills)[-20:]
        ind_vals = (analysis.indicators or {}).get("values") or {}
        status = {
            "project": self.cfg.project_name,
            "prd_section": 2,
            "running": self.running,
            "exchange": self.cfg.exchange,
            "market_type": self.cfg.market_type,
            "trading_mode": self._requested_mode,
            "effective_execution_mode": self.execution.trading_mode,
            "symbol": self.cfg.symbol,
            "cycle": self.cycle,
            "price": price,
            "modules": list(self.cfg.modules),
            "primary_objective": self.cfg.primary_objective,
            "requirements_covered": list(range(1, 16)),
            "capital": {
                "starting_usdt": self.cfg.starting_capital_usdt,
                "equity_usdt": self.execution.portfolio.equity_usdt,
                "quote_usdt": self.execution.portfolio.quote_usdt,
            },
            "analysis": {
                "ready": analysis.ready,
                "note": analysis.note,
                "indicators": {
                    k: (round(v, 6) if isinstance(v, float) else v)
                    for k, v in ind_vals.items()
                },
                "regression": {
                    "trend": (analysis.regression or {}).get("trend"),
                    "slope_bps_per_bar": (analysis.regression or {}).get("slope_bps_per_bar"),
                    "channel_position": (analysis.regression or {}).get("channel_position"),
                    "near_lower": (analysis.regression or {}).get("near_lower"),
                    "near_upper": (analysis.regression or {}).get("near_upper"),
                    "trendline": (analysis.regression or {}).get("trendline"),
                    "channel": (analysis.regression or {}).get("channel"),
                },
                "indicator_config": (analysis.indicators or {}).get("config"),
            },
            "market": {
                "ready": market.ready,
                "structure": market.structure,
                "support_resistance": market.support_resistance,
                "order_book": market.order_book,
                "volume": market.volume,
                "volatility": market.volatility,
            },
            "signal": {
                "action": signal.action,
                "allow_trade": signal.allow_trade,
                "confidence": signal.confidence,
                "reasons": list(signal.reasons),
                "confirmations": list(signal.confirmations),
                "required_confirmations": signal.required_confirmations,
            },
            "risk": {
                "allow": risk.allow,
                "reason": risk.reason,
                "drawdown_pct": risk.drawdown_pct,
                "position_size_usdt": risk.position_size_usdt,
                "stop_loss_pct": risk.stop_loss_pct,
                "take_profit_pct": risk.take_profit_pct,
            },
            "execution": exec_result,
            "analytics": perf,
            "backtest": self.last_backtest,
            "api_monitor": self.client.monitor.as_dict(),
            "security": {
                "live_orders_allowed": sec.live_orders_allowed,
                "reason": sec.reason,
                "legal_requirements_verified": sec.legal_requirements_verified,
                "live_trading_enabled_flag": sec.live_trading_enabled_flag,
                "api_key_present": sec.api_key_present,
                "withdraw_permission_forbidden": sec.withdraw_permission_forbidden,
            },
            "strategy_controls": ctrl.as_dict(),
            "spot_only": True,
            "simulation_capital_usdt": self.cfg.starting_capital_usdt,
            "error": None,
        }
        write_status(self.cfg.status_path, status)
        return status

    def run_forever(self) -> None:
        self.running = True
        logger.info(
            "starting %s mode=%s market=%s capital=%.2f live_allowed=%s",
            self.cfg.project_name,
            self._requested_mode,
            self.cfg.market_type,
            self.cfg.starting_capital_usdt,
            security_state().live_orders_allowed,
        )
        try:
            while self.running:
                status = self.tick()
                logger.info(
                    "cycle=%s px=%s equity=%.2f signal=%s conf=%s live=%s api_ok=%s",
                    status.get("cycle"),
                    status.get("price"),
                    (status.get("capital") or {}).get("equity_usdt") or 0,
                    (status.get("signal") or {}).get("action"),
                    (status.get("signal") or {}).get("confidence"),
                    (status.get("security") or {}).get("live_orders_allowed"),
                    (status.get("api_monitor") or {}).get("ok"),
                )
                time.sleep(max(0.5, float(self.cfg.poll_interval_sec)))
        finally:
            self.running = False
            try:
                write_status(self.cfg.status_path, {**self.tick(), "running": False})
            except Exception:  # noqa: BLE001
                pass
