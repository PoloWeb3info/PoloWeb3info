"""PRD §21 — Admin Permissions role catalog."""

from __future__ import annotations

from typing import Any

# Canonical role ids (header / session values normalize to these)
ROLE_SUPER_ADMIN = "super_admin"
ROLE_TRADING_MANAGER = "trading_manager"
ROLE_VIEWER = "viewer"

ROLE_ALIASES: dict[str, str] = {
    "super_admin": ROLE_SUPER_ADMIN,
    "super-admin": ROLE_SUPER_ADMIN,
    "superadmin": ROLE_SUPER_ADMIN,
    "admin": ROLE_SUPER_ADMIN,
    "trading_manager": ROLE_TRADING_MANAGER,
    "trading-manager": ROLE_TRADING_MANAGER,
    "tradingmanager": ROLE_TRADING_MANAGER,
    "manager": ROLE_TRADING_MANAGER,
    "operator": ROLE_TRADING_MANAGER,  # §19 alias
    "viewer": ROLE_VIEWER,
    "readonly": ROLE_VIEWER,
    "read-only": ROLE_VIEWER,
}

ADMIN_ROLES: tuple[dict[str, Any], ...] = (
    {
        "id": ROLE_SUPER_ADMIN,
        "title": "Super Admin",
        "description": "Complete system control including strategy, risk, API, security, and emergency controls.",
        "capabilities": [
            "complete_system_control",
            "strategy_configuration",
            "risk_configuration",
            "api_management",
            "security_settings",
            "emergency_controls",
        ],
    },
    {
        "id": ROLE_TRADING_MANAGER,
        "title": "Trading Manager",
        "description": "Strategy management, signal monitoring, paper trading control, and trade analytics.",
        "capabilities": [
            "strategy_management",
            "signal_monitoring",
            "paper_trading_control",
            "trade_analytics",
        ],
    },
    {
        "id": ROLE_VIEWER,
        "title": "Viewer",
        "description": "Read-only dashboard, signal history, and performance reports.",
        "capabilities": [
            "read_only_dashboard",
            "signal_history",
            "performance_reports",
        ],
    },
)

# Fine-grained permissions granted per role (super_admin uses "*")
ROLE_PERMISSIONS: dict[str, frozenset[str]] = {
    ROLE_VIEWER: frozenset(
        {
            "dashboard.read",
            "performance.read",
            "system_health.read",
            "signals.read",
            "trades.read",
            "paper.read",
            "api.catalog.read",
            "permissions.read",
        }
    ),
    ROLE_TRADING_MANAGER: frozenset(
        {
            "dashboard.read",
            "performance.read",
            "system_health.read",
            "indicators.read",
            "regression.read",
            "strategies.read",
            "strategies.write",
            "signals.read",
            "trades.read",
            "backtests.read",
            "backtests.write",
            "paper.read",
            "paper.write",
            "bot.control",
            "api.catalog.read",
            "permissions.read",
        }
    ),
    ROLE_SUPER_ADMIN: frozenset({"*"}),
}

# High-risk: Super Admin + explicit confirmation required
HIGH_RISK_ACTIONS: tuple[dict[str, str], ...] = (
    {
        "id": "emergency_stop",
        "permission": "bot.emergency",
        "title": "Emergency Kill Switch",
        "confirm_phrase": "CONFIRM",
    },
    {
        "id": "risk_configuration",
        "permission": "risk.write",
        "title": "Risk Configuration",
        "confirm_phrase": "CONFIRM",
    },
    {
        "id": "security_settings",
        "permission": "security.write",
        "title": "Security Settings Mutation",
        "confirm_phrase": "CONFIRM",
    },
    {
        "id": "api_management",
        "permission": "api.credentials.write",
        "title": "Exchange API Credential Management",
        "confirm_phrase": "CONFIRM",
    },
    {
        "id": "live_trading_gate",
        "permission": "live.unlock",
        "title": "Live Trading Gate Change",
        "confirm_phrase": "CONFIRM",
    },
    {
        "id": "system_control_destructive",
        "permission": "system.destructive",
        "title": "Destructive System Control",
        "confirm_phrase": "CONFIRM",
    },
)

HIGH_RISK_PERMISSIONS: frozenset[str] = frozenset(a["permission"] for a in HIGH_RISK_ACTIONS)

HARD_RULES: tuple[str, ...] = (
    "role_based_access_required",
    "viewer_is_read_only",
    "trading_manager_cannot_change_security_or_risk_or_emergency",
    "high_risk_requires_super_admin",
    "high_risk_requires_additional_confirmation",
    "never_auto_enable_live_after_restart",
)


def full_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "21_admin_permissions",
        "roles": list(ADMIN_ROLES),
        "role_count": len(ADMIN_ROLES),
        "role_permissions": {
            rid: sorted(perms) if "*" not in perms else ["*"] for rid, perms in ROLE_PERMISSIONS.items()
        },
        "high_risk_actions": list(HIGH_RISK_ACTIONS),
        "high_risk_count": len(HIGH_RISK_ACTIONS),
        "high_risk_permissions": sorted(HIGH_RISK_PERMISSIONS),
        "aliases": dict(ROLE_ALIASES),
        "hard_rules": list(HARD_RULES),
        "confirmation_header": "X-Confirm-High-Risk",
        "confirmation_phrase": "CONFIRM",
        "note": (
            "High-risk settings require Super Admin authorization and additional confirmation "
            "via X-Confirm-High-Risk: CONFIRM."
        ),
    }
