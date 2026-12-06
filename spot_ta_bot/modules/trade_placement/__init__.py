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
from .signal_creation import (
    BuyCandidate,
    create_buy_candidate,
    load_buy_candidates,
    persist_buy_candidate,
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
]
