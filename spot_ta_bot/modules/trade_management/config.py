"""PRD §16 — Trade Management page catalog."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

DISPLAY_SECTIONS: tuple[str, ...] = (
    "open_positions",
    "pending_orders",
    "completed_trades",
    "cancelled_orders",
    "rejected_orders",
    "partial_fills",
)

DISPLAY_FIELDS: tuple[str, ...] = (
    "entry_price",
    "average_entry_price",
    "current_price",
    "position_quantity",
    "stop_loss",
    "take_profit",
    "gross_pnl",
    "net_pnl",
    "total_commission",
    "strategy_name",
    "entry_reason",
    "exit_reason",
)

ADMIN_ACTIONS: tuple[dict[str, str], ...] = (
    {"id": "view_trade_details", "title": "View Trade Details", "permission": "read"},
    {"id": "cancel_pending_entry", "title": "Cancel Pending Entry", "permission": "cancel_pending"},
    {"id": "pause_new_entries", "title": "Pause New Entries", "permission": "pause_entries"},
    {"id": "request_simulated_exit", "title": "Request Simulated Exit", "permission": "sim_exit"},
    {"id": "view_chart", "title": "View Chart", "permission": "read"},
    {"id": "view_signal_snapshot", "title": "View Signal Snapshot", "permission": "read"},
    {"id": "export_trade_history", "title": "Export Trade History", "permission": "export"},
)


@dataclass
class TradeManagementPermissions:
    """Administrative action permissions (safety gate)."""

    read: bool = True
    cancel_pending: bool = True
    pause_entries: bool = True
    sim_exit: bool = True
    export: bool = True
    # Live exit never granted by this page
    live_exit: bool = False

    def as_dict(self) -> dict[str, bool]:
        return {
            "read": self.read,
            "cancel_pending": self.cancel_pending,
            "pause_entries": self.pause_entries,
            "sim_exit": self.sim_exit,
            "export": self.export,
            "live_exit": self.live_exit,
        }

    def allows(self, permission: str) -> bool:
        return bool(getattr(self, permission, False))


@dataclass
class TradeManagementConfig:
    permissions: TradeManagementPermissions = field(default_factory=TradeManagementPermissions)
    max_history: int = 500
    require_audit_note_for_mutations: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "sections": list(DISPLAY_SECTIONS),
            "display_fields": list(DISPLAY_FIELDS),
            "actions": list(ADMIN_ACTIONS),
            "permissions": self.permissions.as_dict(),
            "max_history": self.max_history,
            "require_audit_note_for_mutations": self.require_audit_note_for_mutations,
            "hard_rule": "admin_actions_require_permissions_and_audit_records",
        }
