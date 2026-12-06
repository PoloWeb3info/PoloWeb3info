"""B. Backend Engine — independent modules (PRD Architecture)."""

from __future__ import annotations

BACKEND_ENGINES: tuple[dict[str, str], ...] = (
    {"id": "market_data_service", "title": "Binance Market Data Service"},
    {"id": "websocket_manager", "title": "WebSocket Manager"},
    {"id": "indicator_engine", "title": "Technical Indicator Engine"},
    {"id": "regression_engine", "title": "Regression Analysis Engine"},
    {"id": "market_structure_engine", "title": "Market Structure Engine"},
    {"id": "multi_timeframe_engine", "title": "Multi-Timeframe Analysis Engine"},
    {"id": "signal_generation_engine", "title": "Signal Generation Engine"},
    {"id": "strategy_engine", "title": "Strategy Engine"},
    {"id": "risk_engine", "title": "Risk Management Engine"},
    {"id": "stop_take_engine", "title": "Stop-Loss and Take-Profit Engine"},
    {"id": "fee_engine", "title": "Fee Calculation Engine"},
    {"id": "order_engine", "title": "Order Management Engine"},
    {"id": "trade_monitor_engine", "title": "Trade Monitoring Engine"},
    {"id": "portfolio_pnl_engine", "title": "Portfolio and PnL Engine"},
    {"id": "trading_modes_engine", "title": "Paper Trading and Backtesting Modes Engine"},
    {"id": "api_integration_engine", "title": "API Integration Engine"},
    {"id": "database_structure_engine", "title": "Database Structure Engine"},
    {"id": "backend_api_engine", "title": "Backend and API Design Engine"},
    {"id": "security_failure_engine", "title": "Security and Failure Management Engine"},
    {"id": "admin_permissions_engine", "title": "Admin Permissions Engine"},
    {"id": "development_phases_engine", "title": "Development Phases Engine"},
    {"id": "acceptance_criteria_engine", "title": "Final Acceptance Criteria Engine"},
    {"id": "development_instructions_engine", "title": "Important Development Instructions Engine"},
)
