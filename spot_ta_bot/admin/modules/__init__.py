"""Independent Admin Panel modules (PRD Architecture A)."""

from __future__ import annotations

ADMIN_MODULES: tuple[dict[str, str], ...] = (
    {"id": "dashboard", "title": "Dashboard", "path": "/api/admin/dashboard/"},
    {"id": "trading_control", "title": "Trading Control Center", "path": "/api/admin/trading-control/"},
    {"id": "exchange_api", "title": "Exchange API Management", "path": "/api/admin/exchange-api/"},
    {"id": "market_scanner", "title": "Market Scanner", "path": "/api/admin/market-scanner/"},
    {"id": "chart_analysis", "title": "Professional Charting", "path": "/api/admin/chart-analysis/"},
    {"id": "indicators", "title": "Indicator Management", "path": "/api/admin/indicators/"},
    {"id": "regression", "title": "Regression Trend Engine", "path": "/api/admin/regression/"},
    {"id": "market_structure", "title": "Market Structure Engine", "path": "/api/admin/market-structure/"},
    {"id": "multi_timeframe", "title": "Multi-Timeframe Analysis", "path": "/api/admin/multi-timeframe/"},
    {"id": "strategy", "title": "Strategy Management", "path": "/api/admin/strategy/"},
    {"id": "signals", "title": "Signal Generation Engine", "path": "/api/admin/signals/"},
    {"id": "signal_management", "title": "Signal Management", "path": "/api/admin/signal-management/"},
    {"id": "trade_placement", "title": "Trade Placement Workflow", "path": "/api/admin/trade-placement/"},
    {"id": "stop_take", "title": "Stop-Loss / Take-Profit Engine", "path": "/api/admin/stop-take/"},
    {"id": "fee_net_profit", "title": "Fee and Net Profit Engine", "path": "/api/admin/fee-net-profit/"},
    {"id": "trades", "title": "Trade Management", "path": "/api/admin/trades/"},
    {"id": "api_integration", "title": "API Integration", "path": "/api/admin/api-integration/"},
    {"id": "database_structure", "title": "Database Structure", "path": "/api/admin/database-structure/"},
    {"id": "backend_api", "title": "Backend and API Design", "path": "/api/admin/backend-api/"},
    {"id": "risk", "title": "Risk Management", "path": "/api/admin/risk/"},
    {"id": "backtesting", "title": "Backtesting", "path": "/api/admin/backtesting/"},
    {"id": "paper_trading", "title": "Paper Trading", "path": "/api/admin/paper-trading/"},
    {"id": "trading_modes", "title": "Trading Modes (Paper / Backtest / Live Gate)", "path": "/api/admin/trading-modes/"},
    {"id": "portfolio", "title": "Portfolio Management", "path": "/api/admin/portfolio/"},
    {"id": "performance", "title": "Performance Analytics", "path": "/api/admin/performance/"},
    {"id": "notifications", "title": "Notifications", "path": "/api/admin/notifications/"},
    {"id": "logs", "title": "System Logs", "path": "/api/admin/logs/"},
    {"id": "security", "title": "Security Settings", "path": "/api/admin/security/"},
)
