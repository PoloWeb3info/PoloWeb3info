"""Orchestrator — PRD §1/§2 + Architecture B Backend Engines."""

from __future__ import annotations

import logging
import time
from typing import Any

from spot_ta_bot.config import SystemConfig, load_config
from spot_ta_bot.db.service import DatabaseService
from spot_ta_bot.engines import BACKEND_ENGINES
from spot_ta_bot.engines.runtime import BackendRuntime
from spot_ta_bot.modules.backtest import run_backtest
from spot_ta_bot.modules.execution import ExecutionEngine
from spot_ta_bot.modules.risk import RiskEngine
from spot_ta_bot.modules.strategy_controls import load_controls
from spot_ta_bot.security import security_state
from spot_ta_bot.status_io import write_status

logger = logging.getLogger(__name__)


class SpotTABot:
    def __init__(self, cfg: SystemConfig | None = None) -> None:
        self.cfg = cfg or load_config()
        self.cfg.validate()
        mode = self.cfg.trading_mode
        if mode == "live":
            logger.warning("trading_mode=live requested but live orders gated by PRD §2 #15")
        self.execution = ExecutionEngine(
            starting_capital_usdt=self.cfg.starting_capital_usdt,
            trading_mode=mode if mode != "live" else "simulation",
        )
        self._requested_mode = mode
        self.core_risk = RiskEngine(
            self.cfg.starting_capital_usdt,
            stop_loss_pct=self.cfg.stop_loss_pct,
            take_profit_pct=self.cfg.take_profit_pct,
            risk_per_trade_pct=self.cfg.risk_per_trade_pct,
            max_position_frac=self.cfg.max_position_frac,
        )
        self.backend = BackendRuntime(self.cfg, self.execution, self.core_risk)
        self.db = DatabaseService()
        self.db_startup: dict[str, Any] = {}
        self.cycle = 0
        self.running = False
        self.last_backtest: dict[str, Any] | None = None
        self.last_error: str = ""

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
        self.backend.ensure_ws(self.cfg.symbol)

        try:
            md = self.backend.market_data.snapshot(
                self.cfg.symbol, interval=self.cfg.kline_interval, limit=self.cfg.kline_limit
            )
            candles = md["candles"]
            ticker = md["ticker"]
            book = md["order_book"]
            self.last_error = ""
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            status = {
                "project": self.cfg.project_name,
                "prd_section": "architecture_backend",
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
                "api_monitor": self.backend.market_data.monitor.as_dict(),
                "backend_engines": self.backend.engine_status_block(),
                "backend_engine_catalog": list(BACKEND_ENGINES),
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

        analysis = self.backend.build_analysis(self.cfg.symbol, candles)
        market, structure_raw = self.backend.build_market(
            self.cfg.symbol, candles=candles, order_book=book, ticker=ticker
        )
        scored = self.backend.signal_scoring.score(
            symbol=self.cfg.symbol,
            analysis=analysis,
            market=market,
            strategy_enabled=ctrl.master_enabled and ctrl.signal_strategy_enabled,
        )
        signal = scored["signal"]
        risk_eval = self.backend.risk.evaluate(
            equity_usdt=self.execution.portfolio.equity_usdt, signal=signal
        )
        risk = risk_eval["decision"]
        strategy_decision = self.backend.strategy.decide(scored)

        # Fee preview for intended size
        fee_preview = self.backend.fees.calc(risk.position_size_usdt, is_maker=False)

        if self._requested_mode == "live":
            exec_result = {
                "executed": False,
                "reason": f"live_blocked:{sec.reason}",
                "security": sec.reason,
            }
        else:
            exec_result = self.backend.orders.place(
                signal,
                risk,
                price=price,
                strategy_execute=bool(strategy_decision.get("execute") and risk.allow),
                sl_tp_enabled=ctrl.sl_tp_enabled,
            )

        trade_mon = self.backend.trade_monitor.monitor(price)
        pnl = self.backend.portfolio_pnl.snapshot()
        ind_vals = (analysis.indicators or {}).get("values") or {}

        status = {
            "project": self.cfg.project_name,
            "prd_section": "architecture_backend",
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
            "capital": {
                "starting_usdt": self.cfg.starting_capital_usdt,
                "equity_usdt": self.execution.portfolio.equity_usdt,
                "quote_usdt": self.execution.portfolio.quote_usdt,
            },
            "analysis": {
                "ready": analysis.ready,
                "note": analysis.note,
                "indicators": {
                    k: (round(v, 6) if isinstance(v, float) else v) for k, v in ind_vals.items()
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
                "score": scored.get("score"),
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
            "fees": fee_preview,
            "strategy_decision": {
                "execute": strategy_decision.get("execute"),
                "reason": strategy_decision.get("reason"),
            },
            "execution": exec_result,
            "trade_monitor": trade_mon,
            "analytics": pnl.get("pnl"),
            "portfolio_pnl": pnl,
            "backtest": self.last_backtest,
            "api_monitor": self.backend.market_data.monitor.as_dict(),
            "websocket": self.backend.websocket.status(),
            "backend_engines": self.backend.engine_status_block(),
            "backend_engine_catalog": list(BACKEND_ENGINES),
            "market_structure_engine": structure_raw,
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
            "database": self.db.health(),
            "error": None,
        }
        # durable + cache persistence
        status["_candles_for_db"] = candles
        db_write = self.db.persist_cycle(status)
        status.pop("_candles_for_db", None)
        status["database_writes"] = db_write
        status["database"] = self.db.health()
        write_status(self.cfg.status_path, status)
        return status

    def run_forever(self) -> None:
        self.running = True
        self.db_startup = self.db.startup()
        logger.info(
            "starting %s mode=%s backend_engines=%d db_pg=%s db_redis=%s live_allowed=%s",
            self.cfg.project_name,
            self._requested_mode,
            len(BACKEND_ENGINES),
            (self.db_startup.get("postgres") or {}).get("ok"),
            (self.db_startup.get("redis") or {}).get("ok"),
            security_state().live_orders_allowed,
        )
        try:
            while self.running:
                status = self.tick()
                logger.info(
                    "cycle=%s px=%s equity=%.2f signal=%s score=%s ws_msgs=%s api_ok=%s",
                    status.get("cycle"),
                    status.get("price"),
                    (status.get("capital") or {}).get("equity_usdt") or 0,
                    (status.get("signal") or {}).get("action"),
                    (status.get("signal") or {}).get("score"),
                    (status.get("websocket") or {}).get("messages"),
                    (status.get("api_monitor") or {}).get("ok"),
                )
                time.sleep(max(0.5, float(self.cfg.poll_interval_sec)))
        finally:
            self.running = False
            self.backend.websocket.stop()
            try:
                write_status(self.cfg.status_path, {**self.tick(), "running": False})
            except Exception:  # noqa: BLE001
                pass
