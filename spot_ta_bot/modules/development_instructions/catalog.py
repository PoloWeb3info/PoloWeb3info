"""PRD §25 — Important Development Instructions catalog."""

from __future__ import annotations

from typing import Any

FORBIDDEN_APPROACHES: tuple[str, ...] = (
    "simple_rsi_buy_sell_bot",
    "single_indicator_trade_authorization",
    "optimize_only_for_high_win_rate",
    "promise_profitability",
    "auto_enable_live_trading",
)

PLATFORM_REQUIREMENTS: tuple[dict[str, str], ...] = (
    {
        "id": "complete_ta_automated_platform",
        "rule": "Build a complete technical analysis and automated trading platform — not a simple RSI Buy/Sell bot.",
    },
    {
        "id": "regression_as_real_chart_indicator",
        "rule": (
            "Regression Trend must work like a real chart indicator: automatic math, "
            "channel drawings, trend detection, breakout detection, and signal integration."
        ),
    },
    {
        "id": "centralized_analysis_signal_engine",
        "rule": "Technical indicators must work together through a centralized analysis and signal engine.",
    },
    {
        "id": "admin_panel_full_visibility_control",
        "rule": "The Admin Panel must provide complete visibility and control over the system.",
    },
)

PRIORITIES: tuple[dict[str, Any], ...] = (
    {"n": 1, "id": "capital_protection", "title": "Capital protection"},
    {"n": 2, "id": "accurate_indicator_calculations", "title": "Accurate indicator calculations"},
    {"n": 3, "id": "reliable_regression_drawing", "title": "Reliable regression drawing"},
    {"n": 4, "id": "high_quality_signal_filtering", "title": "High-quality signal filtering"},
    {"n": 5, "id": "fee_aware_trading_decisions", "title": "Fee-aware trading decisions"},
    {"n": 6, "id": "reliable_order_state_management", "title": "Reliable order-state management"},
    {"n": 7, "id": "complete_trade_records", "title": "Complete trade records"},
    {"n": 8, "id": "transparent_performance_analytics", "title": "Transparent performance analytics"},
    {"n": 9, "id": "strong_security", "title": "Strong security"},
    {"n": 10, "id": "legal_compliance", "title": "Legal compliance"},
)

EVALUATION_METRICS: tuple[str, ...] = (
    "net_expectancy",
    "profit_factor",
    "drawdown",
    "execution_costs",
    "out_of_sample_performance",
)

FINAL_OBJECTIVE = (
    "Build a professional, modular, fully configurable Binance Spot Technical Analysis "
    "& Automated Trading Platform with a complete Admin Panel, automatic Regression Trend "
    "drawing, multi-indicator signal generation, automated risk management, Paper Trading "
    "and auditable execution infrastructure."
)

HARD_RULES: tuple[str, ...] = (
    "not_a_simple_rsi_buy_sell_bot",
    "no_single_indicator_trade_authorization",
    "do_not_promise_profitability",
    "do_not_optimize_only_for_high_win_rate",
    "evaluate_net_expectancy_profit_factor_drawdown_costs_oos",
    "capital_protection_first",
    "live_disabled_until_legal_compliance",
)


def full_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "25_important_development_instructions",
        "forbidden_approaches": list(FORBIDDEN_APPROACHES),
        "platform_requirements": list(PLATFORM_REQUIREMENTS),
        "requirement_count": len(PLATFORM_REQUIREMENTS),
        "priorities": list(PRIORITIES),
        "priority_count": len(PRIORITIES),
        "evaluation_metrics": list(EVALUATION_METRICS),
        "final_objective": FINAL_OBJECTIVE,
        "hard_rules": list(HARD_RULES),
        "spot_only": True,
        "never_promise_profitability": True,
        "note": (
            "Do not build a simple RSI Buy/Sell bot. Build a complete TA and automated "
            "trading platform. Evaluate net expectancy, profit factor, drawdown, execution "
            "costs and out-of-sample performance — not win rate alone."
        ),
    }
