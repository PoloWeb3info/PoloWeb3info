"""Orchestrator — wires modular engines per PRD §1."""

from __future__ import annotations

import logging
import time
from typing import Any

from spot_ta_bot.config import SystemConfig, load_config
from spot_ta_bot.modules.analysis import AnalysisEngine
from spot_ta_bot.modules.analytics import AnalyticsEngine
from spot_ta_bot.modules.execution import ExecutionEngine
from spot_ta_bot.modules.market import MarketEngine
from spot_ta_bot.modules.risk import RiskEngine
from spot_ta_bot.modules.signals import SignalEngine
from spot_ta_bot.status_io import write_status

logger = logging.getLogger(__name__)


class SpotTABot:
    def __init__(self, cfg: SystemConfig | None = None) -> None:
        self.cfg = cfg or load_config()
        self.cfg.validate()
        self.analysis = AnalysisEngine()
        self.market = MarketEngine()
        self.signals = SignalEngine()
        self.risk = RiskEngine(self.cfg.starting_capital_usdt)
        self.execution = ExecutionEngine(
            starting_capital_usdt=self.cfg.starting_capital_usdt,
            trading_mode=self.cfg.trading_mode,
        )
        self.analytics = AnalyticsEngine()
        self.cycle = 0
        self.running = False

    def build_status(self, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        analysis = self.analysis.evaluate(self.cfg.symbol)
        market = self.market.evaluate(self.cfg.symbol)
        signal = self.signals.generate(
            symbol=self.cfg.symbol, analysis=analysis, market=market
        )
        risk = self.risk.check(
            equity_usdt=self.execution.portfolio.equity_usdt, signal=signal
        )
        exec_result = self.execution.execute(signal, risk)
        perf = self.analytics.snapshot(self.execution.portfolio)
        payload: dict[str, Any] = {
            "project": self.cfg.project_name,
            "prd_section": 1,
            "running": self.running,
            "exchange": self.cfg.exchange,
            "market_type": self.cfg.market_type,
            "trading_mode": self.cfg.trading_mode,
            "symbol": self.cfg.symbol,
            "cycle": self.cycle,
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
                "indicator_count": len(analysis.indicators),
            },
            "market": {"ready": market.ready, "note": market.note},
            "signal": {
                "action": signal.action,
                "allow_trade": signal.allow_trade,
                "confidence": signal.confidence,
                "reasons": list(signal.reasons),
            },
            "risk": {
                "allow": risk.allow,
                "reason": risk.reason,
                "drawdown_pct": risk.drawdown_pct,
            },
            "execution": exec_result,
            "analytics": perf,
            "spot_only": self.cfg.market_type == "spot",
            "simulation_capital_usdt": self.cfg.starting_capital_usdt,
        }
        if extra:
            payload.update(extra)
        return payload

    def tick(self) -> dict[str, Any]:
        self.cycle += 1
        status = self.build_status()
        write_status(self.cfg.status_path, status)
        return status

    def run_forever(self) -> None:
        self.running = True
        logger.info(
            "starting %s mode=%s market=%s capital=%.2f modules=%s",
            self.cfg.project_name,
            self.cfg.trading_mode,
            self.cfg.market_type,
            self.cfg.starting_capital_usdt,
            ",".join(self.cfg.modules),
        )
        try:
            while self.running:
                status = self.tick()
                logger.info(
                    "cycle=%s equity=%.2f signal=%s risk=%s",
                    status["cycle"],
                    status["capital"]["equity_usdt"],
                    status["signal"]["action"],
                    status["risk"]["reason"],
                )
                time.sleep(max(0.5, float(self.cfg.poll_interval_sec)))
        finally:
            self.running = False
            write_status(self.cfg.status_path, self.build_status({"running": False}))
