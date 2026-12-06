"""PRD §11 — How the Bot Should Place a Trade.

Complete signal-to-execution workflow. Orders are never placed from a
single indicator flip (e.g. RSI crossing 30).
"""

from .market_detection import (
    MARKET_DETECTION_CHECKS,
    MarketDetection,
    evaluate_market_detection,
    persist_market_detection,
)
from .fill_confirmation import (
    FILL_RECORD_FIELDS,
    apply_fill_confirmation_to_scored,
    confirm_fill_from_execution,
    load_fill_confirmations,
    persist_fill_confirmation,
)
from .protection_exit import (
    FAILURE_ACTIONS,
    PROTECTION_ACTIONS,
    ProtectionExitConfig,
    evaluate_protection_and_exit,
)
from .trade_completion import (
    COMPLETION_ACTIONS,
    apply_trade_completion_to_scored,
    evaluate_trade_completion,
    last_completion_ts,
    load_trade_completions,
    persist_trade_completion,
)
from .order_placement import (
    ORDER_STYLES,
    TIMEOUT_ACTIONS,
    OrderPlacementConfig,
    apply_order_placement_to_scored,
    handle_unfilled_timeout,
    plan_order_placement,
)
from .position_sizing import (
    POSITION_SIZING_INPUTS,
    PositionSizingConfig,
    apply_position_sizing_to_scored,
    calculate_position_size,
    evaluate_position_sizing,
)
from .risk_validation import (
    RISK_VALIDATION_CHECKS,
    RiskValidationConfig,
    apply_risk_validation_to_scored,
    evaluate_risk_validation,
)
from .signal_creation import (
    BuyCandidate,
    create_buy_candidate,
    load_buy_candidates,
    persist_buy_candidate,
)
from .signal_freshness import (
    evaluate_signal_freshness,
    max_signal_age_sec,
    reset_signal_freshness_for_tests,
)
from .workflow import TRADE_PLACEMENT_STEPS, TradePlacementState

__all__ = [
    "TRADE_PLACEMENT_STEPS",
    "TradePlacementState",
    "MARKET_DETECTION_CHECKS",
    "MarketDetection",
    "evaluate_market_detection",
    "persist_market_detection",
    "BuyCandidate",
    "create_buy_candidate",
    "persist_buy_candidate",
    "load_buy_candidates",
    "evaluate_signal_freshness",
    "max_signal_age_sec",
    "reset_signal_freshness_for_tests",
    "RISK_VALIDATION_CHECKS",
    "RiskValidationConfig",
    "evaluate_risk_validation",
    "apply_risk_validation_to_scored",
    "POSITION_SIZING_INPUTS",
    "PositionSizingConfig",
    "calculate_position_size",
    "evaluate_position_sizing",
    "apply_position_sizing_to_scored",
    "ORDER_STYLES",
    "TIMEOUT_ACTIONS",
    "OrderPlacementConfig",
    "plan_order_placement",
    "handle_unfilled_timeout",
    "apply_order_placement_to_scored",
    "FILL_RECORD_FIELDS",
    "confirm_fill_from_execution",
    "apply_fill_confirmation_to_scored",
    "persist_fill_confirmation",
    "load_fill_confirmations",
    "PROTECTION_ACTIONS",
    "FAILURE_ACTIONS",
    "ProtectionExitConfig",
    "evaluate_protection_and_exit",
    "COMPLETION_ACTIONS",
    "evaluate_trade_completion",
    "apply_trade_completion_to_scored",
    "persist_trade_completion",
    "load_trade_completions",
    "last_completion_ts",
]
