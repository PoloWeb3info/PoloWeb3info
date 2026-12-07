"""Security stubs — arming, kill switch, live gate."""

from futures_ai_bot.security.arming import (
    ArmingState,
    assert_orders_allowed,
    evaluate_arming,
    kill_switch_engaged,
)

__all__ = [
    "ArmingState",
    "assert_orders_allowed",
    "evaluate_arming",
    "kill_switch_engaged",
]
