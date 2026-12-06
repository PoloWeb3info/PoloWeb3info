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
from .workflow import TRADE_PLACEMENT_STEPS, TradePlacementState

__all__ = [
    "TRADE_PLACEMENT_STEPS",
    "TradePlacementState",
    "MARKET_DETECTION_CHECKS",
    "MarketDetection",
    "evaluate_market_detection",
    "persist_market_detection",
]
