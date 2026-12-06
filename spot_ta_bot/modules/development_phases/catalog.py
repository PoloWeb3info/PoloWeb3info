"""PRD §23 — Development Phases catalog."""

from __future__ import annotations

from typing import Any

DEVELOPMENT_PHASES: tuple[dict[str, Any], ...] = (
    {
        "id": "phase_1_foundation",
        "n": 1,
        "title": "Foundation",
        "deliverables": [
            {"id": "admin_authentication", "title": "Admin authentication", "evidence": "admin.deps / security_failure.auth"},
            {"id": "database", "title": "Database", "evidence": "database_structure / postgres"},
            {"id": "binance_public_market_data", "title": "Binance public market data", "evidence": "market_data_service / api_integration"},
            {"id": "websocket_connection", "title": "WebSocket connection", "evidence": "websocket_manager"},
            {"id": "market_scanner", "title": "Market scanner", "evidence": "market_scanner module"},
        ],
    },
    {
        "id": "phase_2_charting",
        "n": 2,
        "title": "Charting",
        "deliverables": [
            {"id": "candlestick_chart", "title": "Candlestick chart", "evidence": "admin chart_analysis / lightweight-charts"},
            {"id": "historical_candles", "title": "Historical candles", "evidence": "Binance klines via market_data_service"},
            {"id": "technical_indicator_overlays", "title": "Technical indicator overlays", "evidence": "indicator_engine + chart overlays"},
            {"id": "automatic_regression_drawing", "title": "Automatic regression drawing", "evidence": "regression_engine"},
            {"id": "support_resistance_drawing", "title": "Support/resistance drawing", "evidence": "market_structure_engine"},
        ],
    },
    {
        "id": "phase_3_analysis_engine",
        "n": 3,
        "title": "Analysis Engine",
        "deliverables": [
            {"id": "indicator_calculations", "title": "Indicator calculations", "evidence": "TechnicalIndicatorEngine"},
            {"id": "regression_calculations", "title": "Regression calculations", "evidence": "RegressionAnalysisEngine"},
            {"id": "market_structure", "title": "Market structure", "evidence": "MarketStructureEngine"},
            {"id": "multi_timeframe_analysis", "title": "Multi-timeframe analysis", "evidence": "MultiTimeframeEngine"},
            {"id": "signal_scoring", "title": "Signal scoring", "evidence": "SignalScoringEngine / §9"},
        ],
    },
    {
        "id": "phase_4_strategy_engine",
        "n": 4,
        "title": "Strategy Engine",
        "deliverables": [
            {"id": "ema_rsi_pullback", "title": "EMA + RSI Pullback", "evidence": "strategy_management strategy_a"},
            {"id": "regression_reclaim", "title": "Regression Reclaim", "evidence": "strategy_management regression reclaim"},
            {"id": "volume_breakout", "title": "Volume Breakout", "evidence": "strategy_management volume breakout"},
            {"id": "bollinger_mean_reversion", "title": "Bollinger Mean Reversion", "evidence": "strategy_management bollinger MR"},
        ],
    },
    {
        "id": "phase_5_risk_engine",
        "n": 5,
        "title": "Risk Engine",
        "deliverables": [
            {"id": "position_sizing", "title": "Position sizing", "evidence": "risk_engine / trade_placement step 4"},
            {"id": "fee_calculation", "title": "Fee calculation", "evidence": "fee_engine / fee_net_profit"},
            {"id": "stop_loss", "title": "Stop-loss", "evidence": "stop_take_engine"},
            {"id": "take_profit", "title": "Take-profit", "evidence": "stop_take_engine"},
            {"id": "daily_loss_limits", "title": "Daily loss limits", "evidence": "paper risk gates / risk engine"},
            {"id": "emergency_controls", "title": "Emergency controls", "evidence": "trading_control kill switch + §21 high-risk"},
        ],
    },
    {
        "id": "phase_6_execution_simulation",
        "n": 6,
        "title": "Execution Simulation",
        "deliverables": [
            {"id": "paper_order_placement", "title": "Paper order placement", "evidence": "order_engine / execution simulation"},
            {"id": "partial_fill_simulation", "title": "Partial fill simulation", "evidence": "trade_placement fill confirmation"},
            {"id": "order_state_management", "title": "Order state management", "evidence": "OrderManagementEngine"},
            {"id": "trade_monitoring", "title": "Trade monitoring", "evidence": "TradeMonitoringEngine"},
            {"id": "pnl_calculation", "title": "PnL calculation", "evidence": "PortfolioPnLEngine"},
        ],
    },
    {
        "id": "phase_7_testing_and_optimization",
        "n": 7,
        "title": "Testing and Optimization",
        "deliverables": [
            {"id": "historical_backtesting", "title": "Historical backtesting", "evidence": "Mode 1 trading_modes"},
            {"id": "out_of_sample_evaluation", "title": "Out-of-sample evaluation", "evidence": "Mode 1 OOS"},
            {"id": "walk_forward_analysis", "title": "Walk-forward analysis", "evidence": "Mode 1 walk-forward"},
            {"id": "live_market_paper_trading", "title": "Live market Paper Trading", "evidence": "Mode 2 paper trading"},
            {"id": "failure_testing", "title": "Failure testing", "evidence": "§20 failure gates + pytest suites"},
        ],
    },
    {
        "id": "phase_8_security_and_compliance",
        "n": 8,
        "title": "Security and Compliance",
        "deliverables": [
            {"id": "security_audit", "title": "Security audit", "evidence": "§20 security_failure controls + audit logs"},
            {"id": "admin_permissions", "title": "Admin permissions", "evidence": "§21 Super Admin / Trading Manager / Viewer"},
            {"id": "api_protection", "title": "API protection", "evidence": "auth/RBAC/rate-limit/CSRF/IP"},
            {"id": "legal_compliance_verification", "title": "Legal compliance verification", "evidence": "LEGAL_REQUIREMENTS_VERIFIED gate"},
            {
                "id": "live_mode_locked",
                "title": "Live mode remains locked unless independently approved",
                "evidence": "security_state live_orders_allowed; never auto-enable",
                "hard_rule": True,
            },
        ],
    },
)

HARD_RULES: tuple[str, ...] = (
    "phases_are_sequential_guidance_not_live_unlock",
    "live_mode_remains_locked_unless_independently_approved",
    "never_auto_enable_live_after_restart",
    "paper_and_backtest_before_any_live_consideration",
)


def full_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "23_development_phases",
        "phases": list(DEVELOPMENT_PHASES),
        "phase_count": len(DEVELOPMENT_PHASES),
        "deliverable_count": sum(len(p["deliverables"]) for p in DEVELOPMENT_PHASES),
        "hard_rules": list(HARD_RULES),
        "live_mode_locked_unless_independently_approved": True,
        "note": (
            "Eight development phases from Foundation through Security and Compliance. "
            "Live mode remains locked unless independently approved."
        ),
    }
