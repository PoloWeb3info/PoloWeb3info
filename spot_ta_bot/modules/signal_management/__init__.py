"""PRD §15 — Admin Signal Management."""

from spot_ta_bot.modules.signal_management.config import (
    DISPLAY_FIELDS,
    SIGNAL_STATUSES,
    SignalManagementConfig,
)
from spot_ta_bot.modules.signal_management.engine import (
    SignalManagementEngine,
    build_managed_signal,
)

__all__ = [
    "DISPLAY_FIELDS",
    "SIGNAL_STATUSES",
    "SignalManagementConfig",
    "SignalManagementEngine",
    "build_managed_signal",
]
