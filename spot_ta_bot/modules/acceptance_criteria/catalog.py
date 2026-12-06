"""PRD §24 — Final Acceptance Criteria catalog."""

from __future__ import annotations

from typing import Any

ACCEPTANCE_CRITERIA: tuple[dict[str, Any], ...] = (
    {
        "n": 1,
        "id": "indicators_calculate_correctly",
        "rule": "All indicators calculate correctly.",
        "evidence": "indicator_engine + indicators admin + pytest signal/indicator suites",
    },
    {
        "n": 2,
        "id": "regression_channels_draw_automatically",
        "rule": "Regression channels draw automatically.",
        "evidence": "regression_engine automatic channel drawing",
    },
    {
        "n": 3,
        "id": "regression_drawings_match_backend",
        "rule": "Regression drawings match backend calculations.",
        "evidence": "chart overlays consume regression_engine values (single source)",
    },
    {
        "n": 4,
        "id": "confirmed_signals_do_not_repaint",
        "rule": "Confirmed historical signals do not repaint.",
        "evidence": "closed-candle analysis + immutable signal snapshots after execution",
    },
    {
        "n": 5,
        "id": "multi_timeframe_analysis_works",
        "rule": "Multiple timeframe analysis works correctly.",
        "evidence": "multi_timeframe_engine + workflow stage",
    },
    {
        "n": 6,
        "id": "signals_explain_entry_reasoning",
        "rule": "Signals explain their entry reasoning.",
        "evidence": "factor_breakdown / reasons / signal management inspect",
    },
    {
        "n": 7,
        "id": "every_trade_passes_risk_engine",
        "rule": "Every trade passes the Risk Engine.",
        "evidence": "Risk→Order hard gate; place_from_approval requires approval",
    },
    {
        "n": 8,
        "id": "fees_slippage_in_net_pnl",
        "rule": "Fees and slippage are included in Net PnL.",
        "evidence": "fee_net_profit + portfolio_pnl with fee schedule",
    },
    {
        "n": 9,
        "id": "paper_partial_fills_and_cancellations",
        "rule": "Paper orders support partial fills and cancellations.",
        "evidence": "trade_placement fill confirmation + pending entry cancel/timeout",
    },
    {
        "n": 10,
        "id": "duplicate_orders_prevented",
        "rule": "Duplicate orders are prevented.",
        "evidence": "§20 register_client_order_id duplicate protection",
    },
    {
        "n": 11,
        "id": "admin_panel_controls_all_modules",
        "rule": "The Admin Panel controls all modules.",
        "evidence": "ADMIN_MODULES registry + /api/admin/* routes",
    },
    {
        "n": 12,
        "id": "system_errors_visible_to_admins",
        "rule": "System errors are visible to administrators.",
        "evidence": "api_monitor, logs module, failure gates, status.json errors",
    },
    {
        "n": 13,
        "id": "all_actions_logged",
        "rule": "All actions are logged.",
        "evidence": "admin API audit + trading control audit + DB audit tables",
    },
    {
        "n": 14,
        "id": "backtesting_without_lookahead",
        "rule": "Historical backtesting works without look-ahead bias.",
        "evidence": "Mode 1 OOS + walk-forward; closed bars only",
    },
    {
        "n": 15,
        "id": "paper_trading_continuous_real_data",
        "rule": "Paper Trading works continuously with real market data.",
        "evidence": "Mode 2 + Binance public REST/WS + simulation execution",
    },
    {
        "n": 16,
        "id": "live_disabled_until_legal_approval",
        "rule": (
            "Live Trading is disabled until legal authorization and "
            "independent approval are satisfied."
        ),
        "evidence": "security_state live_orders_allowed gates",
        "hard_rule": True,
    },
)

HARD_RULES: tuple[str, ...] = (
    "project_incomplete_until_all_criteria_satisfied",
    "live_trading_disabled_until_legal_and_independent_approval",
    "never_auto_enable_live_after_restart",
    "risk_approval_required_before_orders",
    "confirmed_signals_immutable_no_repaint",
)


def full_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "24_final_acceptance_criteria",
        "criteria": list(ACCEPTANCE_CRITERIA),
        "criterion_count": len(ACCEPTANCE_CRITERIA),
        "hard_rules": list(HARD_RULES),
        "live_trading_disabled_until_legal_and_independent_approval": True,
        "note": (
            "The project will not be considered complete until all 16 acceptance "
            "criteria are satisfied. Live Trading stays disabled until legal "
            "authorization and independent approval are satisfied."
        ),
    }
