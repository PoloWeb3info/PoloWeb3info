"""PRD §21 — Admin Permissions."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.admin_permissions.catalog import (
    ADMIN_ROLES,
    HARD_RULES,
    HIGH_RISK_ACTIONS,
    HIGH_RISK_PERMISSIONS,
    ROLE_SUPER_ADMIN,
    ROLE_TRADING_MANAGER,
    ROLE_VIEWER,
    full_catalog,
)
from spot_ta_bot.modules.admin_permissions.confirmation import (
    confirm_phrase_valid,
    is_high_risk_permission,
    require_high_risk_authorization,
)

__all__ = [
    "ADMIN_ROLES",
    "AdminPermissionsEngine",
    "HARD_RULES",
    "HIGH_RISK_ACTIONS",
    "HIGH_RISK_PERMISSIONS",
    "ROLE_SUPER_ADMIN",
    "ROLE_TRADING_MANAGER",
    "ROLE_VIEWER",
    "confirm_phrase_valid",
    "full_catalog",
    "is_high_risk_permission",
    "require_high_risk_authorization",
]


def __getattr__(name: str) -> Any:
    if name == "AdminPermissionsEngine":
        from spot_ta_bot.modules.admin_permissions.engine import AdminPermissionsEngine

        return AdminPermissionsEngine
    raise AttributeError(name)
