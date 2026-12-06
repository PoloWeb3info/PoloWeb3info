"""PRD §20 — Security and Failure Management."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.security_failure.catalog import (
    CRITICAL_FAILURE_RULES,
    HARD_RULES,
    SECURITY_CONTROLS,
    full_catalog,
)
from spot_ta_bot.modules.security_failure.failure import (
    evaluate_failure_gates,
    mark_restart,
    mark_reconcile_complete,
    register_client_order_id,
)

__all__ = [
    "CRITICAL_FAILURE_RULES",
    "HARD_RULES",
    "SECURITY_CONTROLS",
    "SecurityFailureEngine",
    "evaluate_failure_gates",
    "full_catalog",
    "mark_reconcile_complete",
    "mark_restart",
    "register_client_order_id",
]


def __getattr__(name: str) -> Any:
    if name == "SecurityFailureEngine":
        from spot_ta_bot.modules.security_failure.engine import SecurityFailureEngine

        return SecurityFailureEngine
    raise AttributeError(name)
