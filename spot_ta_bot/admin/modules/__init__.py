"""Independent Admin Panel modules (PRD Architecture A)."""

from __future__ import annotations

import os

ADMIN_MODULES: tuple[dict[str, str], ...] = (
    {"id": "dashboard", "title": "Dashboard", "path": "/api/admin/dashboard/"},
    {"id": "trading_control", "title": "Trading Control Center", "path": "/api/admin/trading-control/"},
    {"id": "futures_execution", "title": "Futures Execution", "path": "/api/admin/futures-execution/"},
    {"id": "exchange_api", "title": "Exchange API Management", "path": "/api/admin/exchange-api/"},
    {"id": "market_scanner", "title": "Market Scanner", "path": "/api/admin/market-scanner/"},
    {
        "id": "volume_breakout_top100",
        "title": "Volume Breakout Top 100",
        "path": "/api/admin/volume-breakout-top100/",
    },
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
    {"id": "security_failure", "title": "Security and Failure Management", "path": "/api/admin/security-failure/"},
    {"id": "admin_permissions", "title": "Admin Permissions", "path": "/api/admin/admin-permissions/"},
    {"id": "development_phases", "title": "Development Phases", "path": "/api/admin/development-phases/"},
    {"id": "acceptance_criteria", "title": "Final Acceptance Criteria", "path": "/api/admin/acceptance-criteria/"},
    {"id": "development_instructions", "title": "Important Development Instructions", "path": "/api/admin/development-instructions/"},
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


def _is_futures_mode() -> bool:
    raw = (os.getenv("MARKET_TYPE") or os.getenv("TRADE_MARKET") or "futures").strip().lower()
    return raw in {"futures", "usdtm", "perp", "perpetual", "fapi"}


def get_admin_modules() -> tuple[dict[str, str], ...]:
    """Return visible admin modules for current market mode.

    Futures-first deploys hide spot/paper-oriented workflow pages that confuse
    operators about where live entries are actually placed.
    """
    if not _is_futures_mode():
        return ADMIN_MODULES
    hidden = {"paper_trading", "trade_placement"}
    return tuple(m for m in ADMIN_MODULES if str(m.get("id")) not in hidden)
