"""PRD §19 — Secure internal backend API catalog (not Binance endpoints)."""

from __future__ import annotations

from typing import Any

SCOPE = "internal_application_api_not_binance"

SUGGESTED_ENDPOINTS: tuple[dict[str, Any], ...] = (
    # Dashboard
    {"group": "dashboard", "method": "GET", "path": "/api/admin/dashboard", "permission": "dashboard.read"},
    {"group": "dashboard", "method": "GET", "path": "/api/admin/performance", "permission": "performance.read"},
    {"group": "dashboard", "method": "GET", "path": "/api/admin/system-health", "permission": "system_health.read"},
    # Bot Control
    {"group": "bot_control", "method": "POST", "path": "/api/admin/bot/start-scanner", "permission": "bot.control"},
    {"group": "bot_control", "method": "POST", "path": "/api/admin/bot/stop-scanner", "permission": "bot.control"},
    {"group": "bot_control", "method": "POST", "path": "/api/admin/bot/pause", "permission": "bot.control"},
    {"group": "bot_control", "method": "POST", "path": "/api/admin/bot/resume", "permission": "bot.control"},
    {"group": "bot_control", "method": "POST", "path": "/api/admin/bot/emergency-stop", "permission": "bot.emergency"},
    # Indicators
    {"group": "indicators", "method": "GET", "path": "/api/admin/indicators", "permission": "indicators.read"},
    {"group": "indicators", "method": "PUT", "path": "/api/admin/indicators/{id}", "permission": "indicators.write"},
    {"group": "indicators", "method": "POST", "path": "/api/admin/indicators/recalculate", "permission": "indicators.write"},
    # Regression
    {"group": "regression", "method": "GET", "path": "/api/admin/regression/{symbol}", "permission": "regression.read"},
    {"group": "regression", "method": "GET", "path": "/api/admin/regression/settings", "permission": "regression.read"},
    {"group": "regression", "method": "PUT", "path": "/api/admin/regression/settings", "permission": "regression.write"},
    # Strategies
    {"group": "strategies", "method": "GET", "path": "/api/admin/strategies", "permission": "strategies.read"},
    {"group": "strategies", "method": "PUT", "path": "/api/admin/strategies/{id}", "permission": "strategies.write"},
    {"group": "strategies", "method": "POST", "path": "/api/admin/strategies/{id}/enable", "permission": "strategies.write"},
    {"group": "strategies", "method": "POST", "path": "/api/admin/strategies/{id}/disable", "permission": "strategies.write"},
    # Signals
    {"group": "signals", "method": "GET", "path": "/api/admin/signals", "permission": "signals.read"},
    {"group": "signals", "method": "GET", "path": "/api/admin/signals/{id}", "permission": "signals.read"},
    # Trades
    {"group": "trades", "method": "GET", "path": "/api/admin/trades", "permission": "trades.read"},
    {"group": "trades", "method": "GET", "path": "/api/admin/orders", "permission": "trades.read"},
    {"group": "trades", "method": "GET", "path": "/api/admin/positions", "permission": "trades.read"},
    # Backtesting
    {"group": "backtesting", "method": "POST", "path": "/api/admin/backtests", "permission": "backtests.write"},
    {"group": "backtesting", "method": "GET", "path": "/api/admin/backtests", "permission": "backtests.read"},
    {"group": "backtesting", "method": "GET", "path": "/api/admin/backtests/{id}", "permission": "backtests.read"},
    # Paper Trading
    {"group": "paper_trading", "method": "POST", "path": "/api/admin/paper/start", "permission": "paper.write"},
    {"group": "paper_trading", "method": "POST", "path": "/api/admin/paper/pause", "permission": "paper.write"},
    {"group": "paper_trading", "method": "GET", "path": "/api/admin/paper/performance", "permission": "paper.read"},
)

HARD_RULES: tuple[str, ...] = (
    "internal_application_endpoints_only",
    "not_binance_exchange_endpoints",
    "authentication_required",
    "role_based_permissions",
    "request_validation",
    "audit_logging",
    "appropriate_rate_limiting",
)

SECURITY_CONTROLS: tuple[str, ...] = (
    "authentication",
    "role_based_permissions",
    "validation",
    "audit_logging",
    "rate_limiting",
)


def full_catalog() -> dict[str, Any]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for ep in SUGGESTED_ENDPOINTS:
        groups.setdefault(str(ep["group"]), []).append(dict(ep))
    return {
        "ok": True,
        "section": "19_backend_and_api_design",
        "scope": SCOPE,
        "endpoint_count": len(SUGGESTED_ENDPOINTS),
        "endpoints": list(SUGGESTED_ENDPOINTS),
        "groups": groups,
        "security_controls": list(SECURITY_CONTROLS),
        "hard_rules": list(HARD_RULES),
        "note": "These are internal application endpoints, not Binance endpoints.",
    }
