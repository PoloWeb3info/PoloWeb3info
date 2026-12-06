"""Map §23 deliverables to implemented status in this codebase."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.development_phases.catalog import DEVELOPMENT_PHASES
from spot_ta_bot.security import security_state

# Deliverable ids known to be implemented in the current PRD build (sim/paper).
IMPLEMENTED_DELIVERABLES: frozenset[str] = frozenset(
    {
        # Phase 1
        "admin_authentication",
        "database",
        "binance_public_market_data",
        "websocket_connection",
        "market_scanner",
        # Phase 2
        "candlestick_chart",
        "historical_candles",
        "technical_indicator_overlays",
        "automatic_regression_drawing",
        "support_resistance_drawing",
        # Phase 3
        "indicator_calculations",
        "regression_calculations",
        "market_structure",
        "multi_timeframe_analysis",
        "signal_scoring",
        # Phase 4
        "ema_rsi_pullback",
        "regression_reclaim",
        "volume_breakout",
        "bollinger_mean_reversion",
        # Phase 5
        "position_sizing",
        "fee_calculation",
        "stop_loss",
        "take_profit",
        "daily_loss_limits",
        "emergency_controls",
        # Phase 6
        "paper_order_placement",
        "partial_fill_simulation",
        "order_state_management",
        "trade_monitoring",
        "pnl_calculation",
        # Phase 7
        "historical_backtesting",
        "out_of_sample_evaluation",
        "walk_forward_analysis",
        "live_market_paper_trading",
        "failure_testing",
        # Phase 8
        "security_audit",
        "admin_permissions",
        "api_protection",
        "legal_compliance_verification",
        "live_mode_locked",
    }
)


def evaluate_phase_coverage() -> dict[str, Any]:
    sec = security_state()
    phases_out: list[dict[str, Any]] = []
    implemented_total = 0
    total = 0
    for phase in DEVELOPMENT_PHASES:
        items: list[dict[str, Any]] = []
        for d in phase["deliverables"]:
            total += 1
            did = str(d["id"])
            if did == "live_mode_locked":
                # Enforced lock until independent approval; counts as done while locked.
                locked = not sec.live_orders_allowed
                status = "enforced_locked" if locked else "independently_approved"
                implemented = True  # control exists either way
            else:
                implemented = did in IMPLEMENTED_DELIVERABLES
                status = "implemented" if implemented else "planned"
            if implemented:
                implemented_total += 1
            items.append({**d, "status": status, "implemented": implemented})
        phases_out.append(
            {
                "id": phase["id"],
                "n": phase["n"],
                "title": phase["title"],
                "deliverables": items,
                "deliverable_count": len(items),
                "implemented_count": sum(1 for i in items if i["implemented"]),
                "complete": all(i["implemented"] for i in items),
            }
        )

    return {
        "ok": True,
        "section": "23_development_phases",
        "phases": phases_out,
        "phase_count": len(phases_out),
        "phases_complete": sum(1 for p in phases_out if p["complete"]),
        "deliverable_count": total,
        "implemented_count": implemented_total,
        "completion_pct": round(100.0 * implemented_total / max(total, 1), 1),
        "live_orders_allowed": sec.live_orders_allowed,
        "live_block_reason": sec.reason,
        "live_mode_locked_unless_independently_approved": True,
        "hard_rule": "live_mode_remains_locked_unless_independently_approved",
        "note": (
            "Phases 1–8 tracked against the current sim/paper build. "
            "Live mode remains locked unless independently approved."
        ),
    }
