"""PRD §11 — Ordered trade-placement steps (scaffold).

Step 1 (Market Detection) is implemented. Later steps are declared so the
pipeline can track progress without short-circuiting to an order.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

TRADE_PLACEMENT_STEPS: tuple[dict[str, str], ...] = (
    {
        "id": "market_detection",
        "step": "1",
        "title": "Market Detection",
        "status": "implemented",
        "note": "Scanner/MTF detects a possible trading opportunity — no order yet.",
    },
    {
        "id": "signal_creation",
        "step": "2",
        "title": "Signal Creation",
        "status": "implemented",
        "note": "Signal Engine creates a BUY candidate (symbol, direction, strategy, score, timeframe, status) — not an order.",
    },
    {
        "id": "mandatory_gates",
        "step": "3",
        "title": "Mandatory Gates",
        "status": "linked_9_2",
        "note": "Uses §9.2 mandatory conditions once an opportunity exists.",
    },
    {
        "id": "risk_and_sizing",
        "step": "4",
        "title": "Risk and Sizing",
        "status": "pending_prd",
        "note": "Awaiting next PRD subsection.",
    },
    {
        "id": "authorized_execution",
        "step": "5",
        "title": "Authorized Execution",
        "status": "pending_prd",
        "note": "Awaiting next PRD subsection — never fires from a single indicator.",
    },
)


@dataclass
class TradePlacementState:
    """Tracks progress through §11 without implying an order was placed."""

    section: str = "11_how_the_bot_should_place_a_trade"
    current_step: str = "market_detection"
    market_detection: dict[str, Any] | None = None
    buy_candidate: dict[str, Any] | None = None
    opportunity_detected: bool = False
    may_proceed_to_signal: bool = False
    signal_created: bool = False
    order_placed: bool = False
    blocked_reason: str = ""
    note: str = (
        "Bot must not place a BUY immediately when RSI crosses 30 or when a "
        "single indicator changes direction. Complete signal-to-execution workflow required."
    )

    def as_dict(self) -> dict[str, Any]:
        return {
            "section": self.section,
            "steps": list(TRADE_PLACEMENT_STEPS),
            "current_step": self.current_step,
            "market_detection": self.market_detection,
            "buy_candidate": self.buy_candidate,
            "opportunity_detected": self.opportunity_detected,
            "may_proceed_to_signal": self.may_proceed_to_signal,
            "signal_created": self.signal_created,
            "order_placed": self.order_placed,
            "blocked_reason": self.blocked_reason,
            "note": self.note,
            "hard_rule": "no_immediate_buy_on_single_indicator",
        }
