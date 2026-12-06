"""Backend engine runtime facade — wires all B engines together."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.config import SystemConfig
from spot_ta_bot.engines.fee_engine import FeeCalculationEngine
from spot_ta_bot.engines.indicator_engine import TechnicalIndicatorEngine
from spot_ta_bot.engines.market_data_service import BinanceMarketDataService
from spot_ta_bot.engines.market_structure_engine import MarketStructureEngine
from spot_ta_bot.engines.multi_timeframe_engine import MultiTimeframeEngine
from spot_ta_bot.engines.order_engine import OrderManagementEngine
from spot_ta_bot.engines.portfolio_pnl_engine import PortfolioPnLEngine
from spot_ta_bot.engines.regression_engine import RegressionAnalysisEngine
from spot_ta_bot.engines.risk_engine import RiskManagementEngine
from spot_ta_bot.engines.signal_scoring_engine import SignalScoringEngine
from spot_ta_bot.engines.stop_take_engine import StopTakeEngine
from spot_ta_bot.engines.strategy_engine import StrategyEngine
from spot_ta_bot.engines.trade_monitor_engine import TradeMonitoringEngine
from spot_ta_bot.engines.trading_modes_engine import TradingModesBackendEngine
from spot_ta_bot.engines.websocket_manager import WebSocketManager
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.api_integration import ApiIntegrationEngine
from spot_ta_bot.modules.backend_api import BackendApiEngine
from spot_ta_bot.modules.database_structure import DatabaseStructureEngine
from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.risk.engine import RiskEngine as CoreRisk
from spot_ta_bot.modules.acceptance_criteria import AcceptanceCriteriaEngine
from spot_ta_bot.modules.admin_permissions import AdminPermissionsEngine
from spot_ta_bot.modules.development_instructions import DevelopmentInstructionsEngine
from spot_ta_bot.modules.development_phases import DevelopmentPhasesEngine
from spot_ta_bot.modules.security_failure import SecurityFailureEngine
from spot_ta_bot.modules.stop_take import PaperRiskLimits, StopTakeConfig


class BackendRuntime:
    def __init__(self, cfg: SystemConfig, execution: ExecutionEngine, core_risk: CoreRisk) -> None:
        self.cfg = cfg
        self.market_data = BinanceMarketDataService()
        self.websocket = WebSocketManager()
        self.indicators = TechnicalIndicatorEngine(cfg.indicator)
        self.regression = RegressionAnalysisEngine(cfg.regression)
        self.structure = MarketStructureEngine()
        self.multi_timeframe = MultiTimeframeEngine(
            cfg.multi_timeframe,
            indicator_cfg=cfg.indicator,
            regression_cfg=cfg.regression,
        )
        self.signal_scoring = SignalScoringEngine(
            cfg.indicator,
            min_confirmations=cfg.min_confirmations,
            system_cfg=cfg,
        )
        self.strategy = StrategyEngine()
        self.risk = RiskManagementEngine(core_risk)
        self.stop_take = StopTakeEngine(
            StopTakeConfig(
                stop_mode=str(getattr(cfg, "stop_mode", None) or "fixed_percentage"),
                fixed_stop_pct=float(getattr(cfg, "stop_loss_pct", 1.0) or 1.0),
                risk_reward_ratio=(
                    float(getattr(cfg, "take_profit_pct", 1.5) or 1.5)
                    / max(float(getattr(cfg, "stop_loss_pct", 1.0) or 1.0), 1e-9)
                ),
                paper_limits=PaperRiskLimits(
                    risk_per_trade_pct=float(getattr(cfg, "risk_per_trade_pct", 0.25) or 0.25),
                    max_daily_loss_pct=float(getattr(cfg, "max_daily_loss_pct", 1.0) or 1.0),
                    max_weekly_loss_pct=float(getattr(cfg, "max_weekly_loss_pct", 2.5) or 2.5),
                    max_drawdown_pct=float(getattr(cfg, "max_drawdown_pct", 5.0) or 5.0),
                    max_simultaneous_positions=int(getattr(cfg, "max_simultaneous_positions", 1) or 1),
                    max_consecutive_losses=int(getattr(cfg, "max_consecutive_losses", 3) or 3),
                    validated_for_live=bool(getattr(cfg, "paper_limits_validated_for_live", False)),
                ),
            )
        )
        self.fees = FeeCalculationEngine()
        self.orders = OrderManagementEngine(execution)
        self.trade_monitor = TradeMonitoringEngine(execution)
        self.portfolio_pnl = PortfolioPnLEngine(execution, self.fees)
        self.trading_modes = TradingModesBackendEngine()
        self.api_integration = ApiIntegrationEngine(
            public=self.market_data.client,
            market_ws=self.websocket,
        )
        self.database_structure = DatabaseStructureEngine()
        self.backend_api = BackendApiEngine()
        self.security_failure = SecurityFailureEngine()
        self.admin_permissions = AdminPermissionsEngine()
        self.development_phases = DevelopmentPhasesEngine()
        self.acceptance_criteria = AcceptanceCriteriaEngine()
        self.development_instructions = DevelopmentInstructionsEngine()
        self._ws_started = False

    def ensure_ws(self, symbol: str) -> None:
        if not self._ws_started:
            self.websocket.start(symbol)
            self._ws_started = True
            try:
                self.api_integration.streams.ensure_market_streams(symbol)
            except Exception:  # noqa: BLE001
                pass

    def engine_status_block(self) -> dict[str, Any]:
        return {
            "market_data_service": {"ok": self.market_data.monitor.ok, "monitor": self.market_data.monitor.as_dict()},
            "websocket_manager": self.websocket.status(),
            "indicator_engine": {"ok": True, "config": self.indicators.config.__dict__},
            "regression_engine": {"ok": True, "config": self.regression.config.__dict__},
            "market_structure_engine": {"ok": True},
            "multi_timeframe_engine": {
                "ok": True,
                "config": self.multi_timeframe.config.as_dict(),
            },
            "signal_generation_engine": {
                "ok": True,
                "section": "9_signal_generation_engine",
                "min_confirmations": self.cfg.min_confirmations,
                "inputs": [
                    "regression_trend",
                    "ema",
                    "rsi",
                    "macd",
                    "bollinger_bands",
                    "volume",
                    "adx",
                    "atr",
                    "vwap",
                    "market_structure",
                    "multi_timeframe_trend",
                    "liquidity",
                    "spread",
                ],
            },
            # legacy alias for older status consumers
            "signal_scoring_engine": {
                "ok": True,
                "alias_of": "signal_generation_engine",
                "min_confirmations": self.cfg.min_confirmations,
            },
            "strategy_engine": {"ok": True, "controls": self.strategy.controls().as_dict()},
            "risk_engine": {"ok": True},
            "stop_take_engine": self.stop_take.status(),
            "fee_engine": self.fees.status(),
            "order_engine": self.orders.open_orders_view(),
            "trade_monitor_engine": {"ok": True},
            "portfolio_pnl_engine": {"ok": True},
            "trading_modes_engine": {
                "ok": True,
                "section": "14_paper_trading_and_backtesting",
                "modes": 3,
                "live_disabled_by_default": True,
            },
            "api_integration_engine": {
                "ok": True,
                "section": "17_api_integration",
                "spot_only": True,
                "coverage": {
                    "rest": self.api_integration.client.coverage().get("all_required_covered"),
                    "realtime": self.api_integration.streams.coverage().get("all_required_covered"),
                },
                "rate_limit": self.api_integration.limiter.as_dict(),
            },
            "database_structure_engine": {
                "ok": True,
                "section": "18_database_structure",
                "required_tables": 25,
                "hard_rule": "never_overwrite_actual_exchange_execution_records",
            },
            "backend_api_engine": self.backend_api.evaluate(),
            "security_failure_engine": {
                "ok": True,
                "section": "20_security_and_failure_management",
                "security_is_mandatory": True,
                "control_count": 17,
                "critical_failure_rules": 8,
                "live_never_auto_enabled": True,
            },
            "admin_permissions_engine": {
                "ok": True,
                "section": "21_admin_permissions",
                "roles": 3,
                "high_risk_requires_super_admin_and_confirmation": True,
            },
            "development_phases_engine": {
                "ok": True,
                "section": "23_development_phases",
                "phases": 8,
                "live_mode_locked_unless_independently_approved": True,
            },
            "acceptance_criteria_engine": {
                "ok": True,
                "section": "24_final_acceptance_criteria",
                "criteria": 16,
                "live_trading_disabled_until_legal_and_independent_approval": True,
            },
            "development_instructions_engine": {
                "ok": True,
                "section": "25_important_development_instructions",
                "not_a_simple_rsi_buy_sell_bot": True,
                "never_promise_profitability": True,
                "priorities": 10,
            },
        }

    def build_analysis(self, symbol: str, candles: list[dict[str, float]]) -> AnalysisSnapshot:
        ind = self.indicators.compute(candles)
        reg = self.regression.compute(candles)
        ready = bool(ind.get("ready") and reg.get("ready"))
        return AnalysisSnapshot(
            symbol=symbol,
            indicators=ind,
            regression=reg,
            ready=ready,
            note="ok" if ready else "engine_not_ready",
        )

    def build_market(
        self,
        symbol: str,
        *,
        candles: list[dict[str, float]],
        order_book: dict[str, Any],
        ticker: dict[str, Any],
    ) -> tuple[MarketSnapshot, dict[str, Any]]:
        raw = self.structure.evaluate(symbol, candles=candles, order_book=order_book, ticker=ticker)
        snap = MarketSnapshot(
            symbol=symbol,
            structure=raw.get("structure") or {},
            support_resistance=raw.get("support_resistance") or {},
            order_book=raw.get("order_book") or {},
            volume=raw.get("volume") or {},
            volatility=raw.get("volatility") or {},
            ticker=ticker,
            market_structure=raw.get("market_structure") or {},
            ready=bool(raw.get("ok")),
            note=str(raw.get("note") or ""),
        )
        return snap, raw
