"""PRD §15 — Admin Signal Management page catalog."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

SIGNAL_STATUSES: tuple[str, ...] = (
    "Detected",
    "Analyzing",
    "Qualified",
    "Rejected",
    "Paper Executed",
    "Expired",
    "Cancelled",
)

DISPLAY_FIELDS: tuple[str, ...] = (
    "signal_id",
    "symbol",
    "strategy",
    "direction",
    "timeframe",
    "signal_score",
    "regression_direction",
    "regression_slope",
    "rsi",
    "ema_status",
    "macd_status",
    "volume_status",
    "market_structure",
    "expected_entry",
    "expected_stop_loss",
    "expected_take_profit",
    "expected_net_reward",
    "signal_created_time",
    "signal_expiry",
    "signal_status",
)

# Statuses where core historical fields become immutable
EXECUTED_OR_TERMINAL: frozenset[str] = frozenset(
    {"Paper Executed", "Expired", "Cancelled"}
)
POST_EXECUTION_LOCKED: frozenset[str] = frozenset({"Paper Executed"})


@dataclass
class SignalManagementConfig:
    default_expiry_sec: float = 900.0  # 15 minutes
    max_records: int = 500
    allow_admin_mutate_after_execution: bool = False  # hard rule: never silent

    def as_dict(self) -> dict[str, Any]:
        return {
            "default_expiry_sec": self.default_expiry_sec,
            "max_records": self.max_records,
            "allow_admin_mutate_after_execution": self.allow_admin_mutate_after_execution,
            "statuses": list(SIGNAL_STATUSES),
            "display_fields": list(DISPLAY_FIELDS),
            "hard_rule": "never_silently_change_historical_signal_after_execution;changes_must_be_logged",
        }
