"""PRD §20 — Security and Failure Management catalog."""

from __future__ import annotations

from typing import Any

SECURITY_CONTROLS: tuple[dict[str, str], ...] = (
    {"id": "strong_admin_authentication", "title": "Strong Admin Authentication"},
    {"id": "two_factor_authentication", "title": "Two-Factor Authentication"},
    {"id": "role_based_access_control", "title": "Role-Based Access Control"},
    {"id": "api_secret_encryption", "title": "API Secret Encryption"},
    {"id": "ip_restrictions", "title": "IP Restrictions"},
    {"id": "secure_session_management", "title": "Secure Session Management"},
    {"id": "csrf_protection", "title": "CSRF Protection"},
    {"id": "input_validation", "title": "Input Validation"},
    {"id": "database_backups", "title": "Database Backups"},
    {"id": "audit_logs", "title": "Audit Logs"},
    {"id": "api_error_monitoring", "title": "API Error Monitoring"},
    {"id": "websocket_reconnection", "title": "WebSocket Reconnection"},
    {"id": "rate_limit_management", "title": "Rate Limit Management"},
    {"id": "clock_synchronization", "title": "Clock Synchronization"},
    {"id": "duplicate_order_protection", "title": "Duplicate Order Protection"},
    {"id": "order_reconciliation", "title": "Order Reconciliation"},
    {"id": "data_staleness_detection", "title": "Data Staleness Detection"},
)

CRITICAL_FAILURE_RULES: tuple[dict[str, Any], ...] = (
    {
        "id": "stale_market_data_disables_signals",
        "n": 1,
        "rule": "If market data becomes stale, disable new signals.",
        "effect": "disable_new_signals",
    },
    {
        "id": "binance_disconnect_disables_entries",
        "n": 2,
        "rule": "If Binance disconnects, disable new entries.",
        "effect": "disable_new_entries",
    },
    {
        "id": "order_timeout_reconcile_before_retry",
        "n": 3,
        "rule": "If an order times out, reconcile before retrying.",
        "effect": "reconcile_before_retry",
    },
    {
        "id": "unverified_balance_disables_entries",
        "n": 4,
        "rule": "If an account balance cannot be verified, disable new entries.",
        "effect": "disable_new_entries",
    },
    {
        "id": "risk_calc_failure_rejects_trade",
        "n": 5,
        "rule": "If risk calculations fail, reject the trade.",
        "effect": "reject_trade",
    },
    {
        "id": "unverified_protection_emergency_alert",
        "n": 6,
        "rule": "If protection orders cannot be verified, trigger an emergency alert.",
        "effect": "emergency_alert",
    },
    {
        "id": "restart_reconcile_before_resume",
        "n": 7,
        "rule": "After application restart, reconcile all exchange orders and balances before resuming.",
        "effect": "block_until_reconciled",
    },
    {
        "id": "never_auto_enable_live_after_restart",
        "n": 8,
        "rule": "Never automatically enable live trading after a restart.",
        "effect": "live_stays_gated",
    },
)

HARD_RULES: tuple[str, ...] = (
    "security_is_mandatory",
    "stale_data_disables_new_signals",
    "disconnect_disables_new_entries",
    "timeout_requires_reconcile_before_retry",
    "unverified_balance_disables_new_entries",
    "risk_failure_rejects_trade",
    "unverified_protection_triggers_emergency",
    "restart_requires_reconcile_before_resume",
    "never_auto_enable_live_after_restart",
)


def full_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "20_security_and_failure_management",
        "security_is_mandatory": True,
        "controls": list(SECURITY_CONTROLS),
        "control_count": len(SECURITY_CONTROLS),
        "critical_failure_rules": list(CRITICAL_FAILURE_RULES),
        "rule_count": len(CRITICAL_FAILURE_RULES),
        "hard_rules": list(HARD_RULES),
    }
