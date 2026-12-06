"""Role-based permissions for internal admin API (PRD §19 + §21)."""

from __future__ import annotations

import os
from typing import Any

from spot_ta_bot.modules.admin_permissions.catalog import (
    ROLE_ALIASES,
    ROLE_PERMISSIONS,
    ROLE_SUPER_ADMIN,
    ROLE_TRADING_MANAGER,
    ROLE_VIEWER,
)

# Backward-compatible export used by §19 tests and older callers.
# Keys include both canonical §21 ids and legacy §19 aliases.
ROLES: dict[str, frozenset[str]] = {
    ROLE_VIEWER: ROLE_PERMISSIONS[ROLE_VIEWER],
    ROLE_TRADING_MANAGER: ROLE_PERMISSIONS[ROLE_TRADING_MANAGER],
    ROLE_SUPER_ADMIN: ROLE_PERMISSIONS[ROLE_SUPER_ADMIN],
    # aliases pointing at same permission sets
    "viewer": ROLE_PERMISSIONS[ROLE_VIEWER],
    "operator": ROLE_PERMISSIONS[ROLE_TRADING_MANAGER],
    "admin": ROLE_PERMISSIONS[ROLE_SUPER_ADMIN],
}


def resolve_role(role: str | None = None) -> str:
    """Normalize role header/env to a canonical §21 role id."""
    raw = (role or os.getenv("ADMIN_ROLE") or ROLE_SUPER_ADMIN).strip().lower()
    if raw in ROLE_ALIASES:
        return ROLE_ALIASES[raw]
    # Unknown role: fail closed to viewer (safer than elevating)
    if raw in ROLES:
        # legacy key that somehow wasn't aliased
        if raw in {ROLE_VIEWER, ROLE_TRADING_MANAGER, ROLE_SUPER_ADMIN}:
            return raw
        if raw == "operator":
            return ROLE_TRADING_MANAGER
        if raw == "admin":
            return ROLE_SUPER_ADMIN
    return ROLE_VIEWER


def permissions_for(role: str | None = None) -> frozenset[str]:
    resolved = resolve_role(role)
    return ROLE_PERMISSIONS.get(resolved, ROLE_PERMISSIONS[ROLE_VIEWER])


def has_permission(permission: str, *, role: str | None = None) -> bool:
    perms = permissions_for(role)
    if "*" in perms:
        return True
    return permission in perms


def role_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "21_admin_permissions",
        "canonical_roles": [ROLE_SUPER_ADMIN, ROLE_TRADING_MANAGER, ROLE_VIEWER],
        "roles": {
            ROLE_SUPER_ADMIN: ["*"],
            ROLE_TRADING_MANAGER: sorted(ROLE_PERMISSIONS[ROLE_TRADING_MANAGER]),
            ROLE_VIEWER: sorted(ROLE_PERMISSIONS[ROLE_VIEWER]),
        },
        "aliases": {
            "admin": ROLE_SUPER_ADMIN,
            "operator": ROLE_TRADING_MANAGER,
            "viewer": ROLE_VIEWER,
        },
        "default_role_env": "ADMIN_ROLE",
        "active_role": resolve_role(),
        "legacy_keys_supported": ["admin", "operator", "viewer"],
    }
