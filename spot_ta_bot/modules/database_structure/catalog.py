"""PRD §18 — Required PostgreSQL tables + hard rules."""

from __future__ import annotations

from typing import Any

INDICATOR_CALC_VERSION = "1.0.0"

REQUIRED_TABLES: tuple[str, ...] = (
    "users",
    "admin_roles",
    "admin_permissions",
    "bot_settings",
    "exchange_connections",
    "market_symbols",
    "market_candles",
    "indicator_values",
    "regression_analysis",
    "regression_drawings",
    "market_structure",
    "trading_strategies",
    "strategy_parameters",
    "trading_signals",
    "signal_snapshots",
    "trade_orders",
    "trade_fills",
    "trade_positions",
    "risk_events",
    "daily_performance",
    "backtest_runs",
    "paper_trade_accounts",
    "system_health_logs",
    "security_audit_logs",
    "admin_activity_logs",
)

TABLE_GROUPS: dict[str, tuple[str, ...]] = {
    "admin_identity": ("users", "admin_roles", "admin_permissions"),
    "configuration": ("bot_settings", "exchange_connections"),
    "market_data": ("market_symbols", "market_candles", "indicator_values"),
    "analysis": ("regression_analysis", "regression_drawings", "market_structure"),
    "strategy_signals": (
        "trading_strategies",
        "strategy_parameters",
        "trading_signals",
        "signal_snapshots",
    ),
    "execution": ("trade_orders", "trade_fills", "trade_positions"),
    "risk_performance": ("risk_events", "daily_performance", "backtest_runs", "paper_trade_accounts"),
    "ops_audit": ("system_health_logs", "security_audit_logs", "admin_activity_logs"),
}

HARD_RULES: tuple[str, ...] = (
    "postgresql_only_for_durable_records",
    "financial_amounts_use_numeric_decimal_precision",
    "timestamps_stored_as_timestamptz_utc",
    "store_source_candle_timestamp_and_indicator_calc_version",
    "never_overwrite_actual_exchange_execution_records",
)

FINANCIAL_NUMERIC_COLUMNS: dict[str, tuple[str, ...]] = {
    "market_candles": ("open", "high", "low", "close", "volume", "quote_volume"),
    "trade_orders": ("qty", "price", "stop_price", "fee_usdt"),
    "trade_fills": ("qty", "price", "quote_qty", "fee_usdt", "commission", "pnl_usdt"),
    "trade_positions": (
        "qty",
        "entry_price",
        "average_entry_price",
        "mark_price",
        "stop_loss",
        "take_profit",
        "realized_pnl_usdt",
        "unrealized_pnl_usdt",
        "total_commission_usdt",
    ),
    "daily_performance": (
        "starting_equity_usdt",
        "ending_equity_usdt",
        "realized_pnl_usdt",
        "unrealized_pnl_usdt",
        "fees_usdt",
        "gross_pnl_usdt",
        "net_pnl_usdt",
    ),
    "paper_trade_accounts": (
        "starting_capital_usdt",
        "equity_usdt",
        "available_balance_usdt",
        "locked_balance_usdt",
    ),
}

REPRODUCIBILITY_TABLES: tuple[str, ...] = (
    "indicator_values",
    "regression_analysis",
    "regression_drawings",
    "market_structure",
    "trading_signals",
    "signal_snapshots",
)

IMMUTABLE_EXECUTION_TABLES: tuple[str, ...] = ("trade_orders", "trade_fills")


def full_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "18_database_structure",
        "engine": "postgresql",
        "required_tables": list(REQUIRED_TABLES),
        "table_count": len(REQUIRED_TABLES),
        "groups": {k: list(v) for k, v in TABLE_GROUPS.items()},
        "hard_rules": list(HARD_RULES),
        "financial_numeric_columns": {k: list(v) for k, v in FINANCIAL_NUMERIC_COLUMNS.items()},
        "reproducibility": {
            "tables": list(REPRODUCIBILITY_TABLES),
            "fields": ["source_candle_time", "source_candle_time_ms", "indicator_calc_version"],
            "indicator_calc_version_default": INDICATOR_CALC_VERSION,
        },
        "immutability": {
            "tables": list(IMMUTABLE_EXECUTION_TABLES),
            "rule": "never_overwrite_actual_exchange_execution_records",
            "enforcement": "triggers_forbid_update_delete_on_exchange_execution_rows",
        },
        "timestamp_policy": "timestamptz_utc_internally",
        "decimal_policy": "numeric_36_18_for_financial_amounts",
    }
