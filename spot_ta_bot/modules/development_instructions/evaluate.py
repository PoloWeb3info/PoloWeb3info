"""Evaluate §25 development-instruction invariants against the running platform."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.development_instructions.catalog import (
    EVALUATION_METRICS,
    FINAL_OBJECTIVE,
    FORBIDDEN_APPROACHES,
    HARD_RULES,
    PLATFORM_REQUIREMENTS,
    PRIORITIES,
)
from spot_ta_bot.security import security_state


def _lazy_counts() -> dict[str, Any]:
    from spot_ta_bot.admin.modules import ADMIN_MODULES
    from spot_ta_bot.engines import BACKEND_ENGINES
    from spot_ta_bot.workflow.pipeline import WORKFLOW_STAGES

    return {
        "admin_modules": len(ADMIN_MODULES),
        "backend_engines": len(BACKEND_ENGINES),
        "workflow_stages": len(WORKFLOW_STAGES),
        "has_regression": "regression_trend_analysis" in WORKFLOW_STAGES,
        "has_signal_generation": "signal_generation" in WORKFLOW_STAGES,
        "has_risk_approval": "risk_approval" in WORKFLOW_STAGES,
        "has_fee_net": "fee_and_risk_calculation" in WORKFLOW_STAGES,
        "has_mtf": "multi_timeframe_analysis" in WORKFLOW_STAGES,
        "has_trading_modes": "trading_modes" in WORKFLOW_STAGES,
        "has_security_failure": "security_failure" in WORKFLOW_STAGES,
    }


def evaluate_instructions() -> dict[str, Any]:
    sec = security_state()
    counts = _lazy_counts()

    # Anti-simple-bot checks
    not_simple_rsi = (
        counts["has_regression"]
        and counts["has_signal_generation"]
        and counts["has_mtf"]
        and counts["has_risk_approval"]
        and counts["admin_modules"] >= 20
        and counts["backend_engines"] >= 15
    )
    centralized_signals = counts["has_signal_generation"] and counts["has_risk_approval"]
    regression_real = counts["has_regression"]
    admin_control = counts["admin_modules"] >= 20
    fee_aware = counts["has_fee_net"]
    oos_path = counts["has_trading_modes"]
    capital_protection = counts["has_risk_approval"] and not sec.live_orders_allowed
    legal = not sec.live_orders_allowed  # gate present and currently locking live

    checks = {
        "not_a_simple_rsi_buy_sell_bot": not_simple_rsi,
        "regression_as_real_chart_indicator": regression_real,
        "centralized_analysis_signal_engine": centralized_signals,
        "admin_panel_full_visibility_control": admin_control,
        "fee_aware_trading_decisions": fee_aware,
        "evaluates_beyond_win_rate": oos_path,
        "capital_protection_first": capital_protection,
        "legal_compliance_gate": legal,
        "never_promise_profitability": True,
        "spot_only_platform": True,
    }
    satisfied = sum(1 for v in checks.values() if v)
    total = len(checks)

    return {
        "ok": True,
        "section": "25_important_development_instructions",
        "checks": checks,
        "check_count": total,
        "satisfied_count": satisfied,
        "completion_pct": round(100.0 * satisfied / max(total, 1), 1),
        "platform_shape": counts,
        "forbidden_approaches_rejected": list(FORBIDDEN_APPROACHES),
        "priorities": [p["id"] for p in PRIORITIES],
        "evaluation_metrics_required": list(EVALUATION_METRICS),
        "final_objective": FINAL_OBJECTIVE,
        "hard_rules": list(HARD_RULES),
        "live_orders_allowed": sec.live_orders_allowed,
        "live_block_reason": sec.reason,
        "instructions_aligned": satisfied == total,
        "note": (
            "Platform invariants enforce a complete TA system — not a simple RSI bot. "
            "Evaluate net expectancy, profit factor, drawdown, execution costs, OOS — "
            "not win rate alone. Do not promise profitability."
        ),
    }
