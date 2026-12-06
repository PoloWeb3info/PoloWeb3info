"""PRD §11 — Ordered trade-placement steps (scaffold).

Steps 1–8 are implemented. Later steps (if any) are declared so the
pipeline can track progress without short-circuiting to an order.
"""

from __future__ import annotations

from dataclasses import dataclass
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
        "id": "risk_validation",
        "step": "3",
        "title": "Risk Validation",
        "status": "implemented",
        "note": "Risk Engine checks equity, balance, positions, size, SL, fees, slippage, daily loss, net reward — reject if any fails.",
    },
    {
        "id": "position_sizing",
        "step": "4",
        "title": "Position Sizing",
        "status": "implemented",
        "note": "Quantity from max permitted risk using entry, estimated exit, stop, commissions, slippage — not SL% alone.",
    },
    {
        "id": "order_placement",
        "step": "5",
        "title": "Order Placement",
        "status": "implemented",
        "note": "Prefer limit/post-only; marketable/market only within strategy slippage; never chase; timeout cancel→verify→reconcile→re-evaluate.",
    },
    {
        "id": "fill_confirmation",
        "step": "6",
        "title": "Fill Confirmation",
        "status": "implemented",
        "note": "Wait for execution events; record qty, avg price, commission, asset, time, status — submitted ≠ completed trade.",
    },
    {
        "id": "protection_and_exit",
        "step": "7",
        "title": "Protection and Exit",
        "status": "implemented",
        "note": "Avg entry → recalc SL/TP → place protection → verify → monitor; on fail stop entries + critical alert + emergency.",
    },
    {
        "id": "trade_completion",
        "step": "8",
        "title": "Trade Completion",
        "status": "implemented",
        "note": "On close: exit fills → gross PnL → commissions → execution costs → realized net → performance → strategy snapshot.",
    },
)


@dataclass
class TradePlacementState:
    """Tracks progress through §11 without implying an order was placed."""

    section: str = "11_how_the_bot_should_place_a_trade"
    current_step: str = "market_detection"
    market_detection: dict[str, Any] | None = None
    buy_candidate: dict[str, Any] | None = None
    risk_validation: dict[str, Any] | None = None
    position_sizing: dict[str, Any] | None = None
    order_placement: dict[str, Any] | None = None
    fill_confirmation: dict[str, Any] | None = None
    protection_and_exit: dict[str, Any] | None = None
    trade_completion: dict[str, Any] | None = None
    opportunity_detected: bool = False
    may_proceed_to_signal: bool = False
    signal_created: bool = False
    risk_validated: bool = False
    position_sized: bool = False
    order_planned: bool = False
    order_placed: bool = False
    fill_confirmed: bool = False
    trade_completed: bool = False
    protection_active: bool = False
    cycle_completed: bool = False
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
            "risk_validation": self.risk_validation,
            "position_sizing": self.position_sizing,
            "order_placement": self.order_placement,
            "fill_confirmation": self.fill_confirmation,
            "protection_and_exit": self.protection_and_exit,
            "trade_completion": self.trade_completion,
            "opportunity_detected": self.opportunity_detected,
            "may_proceed_to_signal": self.may_proceed_to_signal,
            "signal_created": self.signal_created,
            "risk_validated": self.risk_validated,
            "position_sized": self.position_sized,
            "order_planned": self.order_planned,
            "order_placed": self.order_placed,
            "fill_confirmed": self.fill_confirmed,
            "trade_completed": self.trade_completed,
            "protection_active": self.protection_active,
            "cycle_completed": self.cycle_completed,
            "blocked_reason": self.blocked_reason,
            "note": self.note,
            "hard_rule": "no_immediate_buy_on_single_indicator",
        }
