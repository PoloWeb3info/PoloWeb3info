"""High-risk confirmation gate (PRD §21)."""

from __future__ import annotations

import hmac
import time
from typing import Any

from spot_ta_bot.modules.admin_permissions.catalog import (
    HIGH_RISK_ACTIONS,
    HIGH_RISK_PERMISSIONS,
    ROLE_SUPER_ADMIN,
)

CONFIRM_HEADER = "X-Confirm-High-Risk"
CONFIRM_PHRASE = "CONFIRM"


def is_high_risk_permission(permission: str) -> bool:
    return permission in HIGH_RISK_PERMISSIONS


def confirm_phrase_valid(provided: str | None) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(str(provided).strip(), CONFIRM_PHRASE)


def require_high_risk_authorization(
    *,
    role: str,
    permission: str,
    confirm_header: str | None,
) -> dict[str, Any]:
    """Return ok/denied for a high-risk permission attempt."""
    if not is_high_risk_permission(permission):
        return {"ok": True, "high_risk": False, "permission": permission, "role": role}

    if role != ROLE_SUPER_ADMIN:
        return {
            "ok": False,
            "high_risk": True,
            "permission": permission,
            "role": role,
            "error": "super_admin_required",
            "detail": "High-risk settings require Super Admin authorization",
        }

    if not confirm_phrase_valid(confirm_header):
        return {
            "ok": False,
            "high_risk": True,
            "permission": permission,
            "role": role,
            "error": "confirmation_required",
            "detail": f"Send {CONFIRM_HEADER}: {CONFIRM_PHRASE}",
            "confirmation_header": CONFIRM_HEADER,
            "confirmation_phrase": CONFIRM_PHRASE,
        }

    return {
        "ok": True,
        "high_risk": True,
        "permission": permission,
        "role": role,
        "confirmed": True,
        "confirmed_at": time.time(),
    }


def high_risk_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "21_admin_permissions",
        "confirmation_header": CONFIRM_HEADER,
        "confirmation_phrase": CONFIRM_PHRASE,
        "actions": list(HIGH_RISK_ACTIONS),
        "rule": "high_risk_requires_super_admin_and_additional_confirmation",
    }
