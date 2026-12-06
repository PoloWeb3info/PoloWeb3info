"""Role-based permissions for internal admin API (PRD §19)."""

from __future__ import annotations

import os
from typing import Any

ROLES: dict[str, frozenset[str]] = {
    "viewer": frozenset(
        {
            "dashboard.read",
            "performance.read",
            "system_health.read",
            "indicators.read",
            "regression.read",
            "strategies.read",
            "signals.read",
            "trades.read",
            "backtests.read",
            "paper.read",
            "api.catalog.read",
        }
    ),
    "operator": frozenset(
        {
            "dashboard.read",
            "performance.read",
            "system_health.read",
            "indicators.read",
            "indicators.write",
            "regression.read",
            "regression.write",
            "strategies.read",
            "signals.read",
            "trades.read",
            "backtests.read",
            "backtests.write",
            "paper.read",
            "paper.write",
            "bot.control",
            "api.catalog.read",
        }
    ),
    "admin": frozenset({"*"}),
}


def resolve_role(role: str | None = None) -> str:
    raw = (role or os.getenv("ADMIN_ROLE") or "admin").strip().lower()
    if raw not in ROLES:
        return "admin"
    return raw


def permissions_for(role: str | None = None) -> frozenset[str]:
    return ROLES[resolve_role(role)]


def has_permission(permission: str, *, role: str | None = None) -> bool:
    perms = permissions_for(role)
    if "*" in perms:
        return True
    return permission in perms


def role_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "roles": {k: sorted(v) if "*" not in v else ["*"] for k, v in ROLES.items()},
        "default_role_env": "ADMIN_ROLE",
        "active_role": resolve_role(),
    }
