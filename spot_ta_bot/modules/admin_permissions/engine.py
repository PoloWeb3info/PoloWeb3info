"""PRD §21 — Admin Permissions engine."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.admin_permissions.catalog import (
    ADMIN_ROLES,
    HARD_RULES,
    HIGH_RISK_ACTIONS,
    ROLE_SUPER_ADMIN,
    ROLE_TRADING_MANAGER,
    ROLE_VIEWER,
    full_catalog,
)
from spot_ta_bot.modules.admin_permissions.confirmation import high_risk_catalog
from spot_ta_bot.modules.backend_api.rbac import has_permission, permissions_for, resolve_role, role_catalog


class AdminPermissionsEngine:
    name = "Admin Permissions"
    engine_id = "admin_permissions_engine"
    section = "21_admin_permissions"

    def evaluate(self, *, role: str | None = None) -> dict[str, Any]:
        resolved = resolve_role(role)
        perms = permissions_for(resolved)
        return {
            "ok": True,
            "section": self.section,
            "engine": self.engine_id,
            "active_role": resolved,
            "role_count": len(ADMIN_ROLES),
            "roles": [r["id"] for r in ADMIN_ROLES],
            "permissions": sorted(perms) if "*" not in perms else ["*"],
            "high_risk_action_count": len(HIGH_RISK_ACTIONS),
            "high_risk_requires_super_admin": True,
            "high_risk_requires_confirmation": True,
            "checks": {
                "viewer_read_only": not has_permission("bot.control", role=ROLE_VIEWER)
                and not has_permission("strategies.write", role=ROLE_VIEWER),
                "trading_manager_strategy_ok": has_permission("strategies.write", role=ROLE_TRADING_MANAGER),
                "trading_manager_no_emergency": not has_permission("bot.emergency", role=ROLE_TRADING_MANAGER),
                "trading_manager_no_security": not has_permission("security.write", role=ROLE_TRADING_MANAGER),
                "trading_manager_no_risk_write": not has_permission("risk.write", role=ROLE_TRADING_MANAGER),
                "super_admin_full": has_permission("bot.emergency", role=ROLE_SUPER_ADMIN)
                and has_permission("security.write", role=ROLE_SUPER_ADMIN),
            },
            "hard_rules": list(HARD_RULES),
            "rbac": role_catalog(),
            "high_risk": high_risk_catalog(),
            "note": (
                "Create role-based access: Super Admin, Trading Manager, Viewer. "
                "High-risk settings require Super Admin authorization and additional confirmation."
            ),
        }

    def status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "ok": True,
            "section": self.section,
            "catalog": full_catalog(),
            "evaluate": self.evaluate(),
        }

    def admin_overview(self) -> dict[str, Any]:
        cat = full_catalog()
        ev = self.evaluate()
        return {
            "ok": True,
            "module": "admin_permissions",
            "section": self.section,
            "title": "Admin Permissions",
            "roles": cat["roles"],
            "role_count": cat["role_count"],
            "high_risk_actions": cat["high_risk_actions"],
            "high_risk_count": cat["high_risk_count"],
            "hard_rules": cat["hard_rules"],
            "confirmation_header": cat["confirmation_header"],
            "confirmation_phrase": cat["confirmation_phrase"],
            "coverage": ev,
            "features": [r["id"] for r in ADMIN_ROLES] + [a["id"] for a in HIGH_RISK_ACTIONS],
            "hard_rule": "high_risk_requires_super_admin_and_additional_confirmation",
            "note": cat["note"],
        }
