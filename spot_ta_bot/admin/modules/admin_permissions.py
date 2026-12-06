"""PRD §21 — Admin Permissions module."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Header
from pydantic import BaseModel, Field

from spot_ta_bot.admin.deps import require_admin
from spot_ta_bot.admin.security_deps import require_secure
from spot_ta_bot.modules.admin_permissions import AdminPermissionsEngine, full_catalog
from spot_ta_bot.modules.admin_permissions.confirmation import (
    CONFIRM_HEADER,
    CONFIRM_PHRASE,
    high_risk_catalog,
    require_high_risk_authorization,
)
from spot_ta_bot.modules.backend_api.rbac import has_permission, resolve_role, role_catalog
from spot_ta_bot.runtime_registry import get_bot

router = APIRouter(prefix="/api/admin/admin-permissions", tags=["Admin: Admin Permissions §21"])


def _engine() -> AdminPermissionsEngine:
    bot = get_bot()
    if bot is not None and hasattr(bot, "backend") and hasattr(bot.backend, "admin_permissions"):
        return bot.backend.admin_permissions
    return AdminPermissionsEngine()


@router.get("/")
async def admin_permissions_overview(_: None = Depends(require_admin)) -> dict:
    return _engine().admin_overview()


@router.get("/catalog")
async def admin_permissions_catalog(_: None = Depends(require_admin)) -> dict:
    return full_catalog()


@router.get("/roles")
async def admin_permissions_roles(_: dict = Depends(require_secure("permissions.read"))) -> dict:
    return {
        "ok": True,
        "section": "21_admin_permissions",
        "rbac": role_catalog(),
        "catalog_roles": full_catalog()["roles"],
    }


@router.get("/high-risk")
async def admin_permissions_high_risk(_: dict = Depends(require_secure("permissions.read"))) -> dict:
    return high_risk_catalog()


@router.get("/me")
async def admin_permissions_me(
    x_admin_role: str | None = Header(default=None),
    _: dict = Depends(require_secure("permissions.read")),
) -> dict:
    role = resolve_role(x_admin_role)
    return {
        "ok": True,
        "section": "21_admin_permissions",
        "role": role,
        "evaluate": _engine().evaluate(role=role),
        "can": {
            "strategies.write": has_permission("strategies.write", role=role),
            "paper.write": has_permission("paper.write", role=role),
            "bot.control": has_permission("bot.control", role=role),
            "bot.emergency": has_permission("bot.emergency", role=role),
            "risk.write": has_permission("risk.write", role=role),
            "security.write": has_permission("security.write", role=role),
            "api.credentials.write": has_permission("api.credentials.write", role=role),
        },
    }


class HighRiskProbeBody(BaseModel):
    permission: str = Field(..., min_length=3, max_length=64)


@router.post("/high-risk/probe")
async def admin_permissions_high_risk_probe(
    body: HighRiskProbeBody,
    x_admin_role: str | None = Header(default=None),
    x_confirm_high_risk: str | None = Header(default=None, alias=CONFIRM_HEADER),
    auth: dict = Depends(require_secure("permissions.read", mutating=True)),
) -> dict:
    """Dry-run whether a high-risk action would be authorized (does not execute it)."""
    role = auth.get("role") or resolve_role(x_admin_role)
    gate = require_high_risk_authorization(
        role=role,
        permission=body.permission,
        confirm_header=x_confirm_high_risk,
    )
    return {
        "ok": True,
        "section": "21_admin_permissions",
        "probe": gate,
        "confirmation_header": CONFIRM_HEADER,
        "confirmation_phrase": CONFIRM_PHRASE,
        "note": "Probe only — no high-risk mutation executed",
    }
