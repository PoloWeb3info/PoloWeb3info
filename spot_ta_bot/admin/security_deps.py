"""PRD §19/§20/§21 secure deps: auth + 2FA + RBAC + high-risk confirm + IP + session/CSRF + rate limit + audit."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import Cookie, Header, HTTPException, Request

from spot_ta_bot.admin.deps import PASSWORD, SESSION_COOKIE
from spot_ta_bot.modules.admin_permissions.confirmation import (
    CONFIRM_HEADER,
    is_high_risk_permission,
    require_high_risk_authorization,
)
from spot_ta_bot.modules.backend_api.audit import record_api_audit
from spot_ta_bot.modules.backend_api.rate_limit import global_limiter
from spot_ta_bot.modules.backend_api.rbac import has_permission, resolve_role
from spot_ta_bot.modules.security_failure.auth import (
    get_session,
    ip_allowed,
    timing_safe_password_check,
    totp_enabled,
    totp_secret,
    validate_csrf,
    verify_totp,
)


def require_secure(
    permission: str,
    *,
    mutating: bool = False,
    high_risk: bool = False,
) -> Callable[..., dict[str, Any]]:
    """FastAPI dependency factory enforcing auth, RBAC, high-risk confirm, rate limit, and audit."""

    async def _dep(
        request: Request,
        x_admin_password: str | None = Header(default=None),
        x_admin_role: str | None = Header(default=None),
        x_admin_session: str | None = Header(default=None),
        x_csrf_token: str | None = Header(default=None),
        x_admin_totp: str | None = Header(default=None),
        x_confirm_high_risk: str | None = Header(default=None, alias=CONFIRM_HEADER),
        spot_ta_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    ) -> dict[str, Any]:
        path = request.url.path
        method = request.method
        actor = "admin"
        client_ip = request.client.host if request.client else None

        if not ip_allowed(client_ip):
            record_api_audit(
                actor="anonymous",
                method=method,
                path=path,
                permission=permission,
                ok=False,
                detail={"error": "ip_not_allowed", "ip": client_ip},
            )
            raise HTTPException(status_code=403, detail="ip_not_allowed")

        session = get_session(spot_ta_session) or get_session(x_admin_session)
        authed = False
        role = resolve_role(x_admin_role)

        if session is not None:
            authed = True
            role = session.role or role
            if mutating and not validate_csrf(session, x_csrf_token, mutating=True):
                record_api_audit(
                    actor=actor,
                    method=method,
                    path=path,
                    permission=permission,
                    ok=False,
                    detail={"error": "csrf_invalid"},
                )
                raise HTTPException(status_code=403, detail="csrf_invalid")
        elif timing_safe_password_check(x_admin_password, PASSWORD):
            authed = True
        else:
            record_api_audit(
                actor="anonymous",
                method=method,
                path=path,
                permission=permission,
                ok=False,
                detail={"error": "authentication_required"},
            )
            raise HTTPException(status_code=401, detail="Authentication required")

        if not authed:
            raise HTTPException(status_code=401, detail="Authentication required")

        if totp_enabled() and not verify_totp(totp_secret(), x_admin_totp or ""):
            record_api_audit(
                actor=actor,
                method=method,
                path=path,
                permission=permission,
                ok=False,
                detail={"error": "totp_required_or_invalid"},
            )
            raise HTTPException(status_code=401, detail="totp_required_or_invalid")

        if not has_permission(permission, role=role):
            record_api_audit(
                actor=actor,
                method=method,
                path=path,
                permission=permission,
                ok=False,
                detail={"error": "permission_denied", "role": role},
            )
            raise HTTPException(status_code=403, detail=f"permission_denied:{permission}")

        # §21 high-risk: Super Admin + additional confirmation
        needs_high_risk = high_risk or is_high_risk_permission(permission)
        high_risk_gate: dict[str, Any] | None = None
        if needs_high_risk:
            high_risk_gate = require_high_risk_authorization(
                role=role,
                permission=permission if is_high_risk_permission(permission) else "system.destructive",
                confirm_header=x_confirm_high_risk,
            )
            if not high_risk_gate.get("ok"):
                record_api_audit(
                    actor=actor,
                    method=method,
                    path=path,
                    permission=permission,
                    ok=False,
                    detail={"error": high_risk_gate.get("error"), "high_risk": high_risk_gate},
                )
                raise HTTPException(
                    status_code=403,
                    detail=high_risk_gate.get("error") or "high_risk_denied",
                )

        gate = global_limiter().allow(key=f"{role}:{actor}", mutating=mutating)
        if not gate.get("allowed"):
            record_api_audit(
                actor=actor,
                method=method,
                path=path,
                permission=permission,
                ok=False,
                detail={"error": gate.get("reason"), "rate_limit": gate},
            )
            raise HTTPException(status_code=429, detail=gate.get("reason") or "rate_limited")

        record_api_audit(
            actor=actor,
            method=method,
            path=path,
            permission=permission,
            ok=True,
            detail={
                "role": role,
                "mutating": mutating,
                "session": bool(session),
                "high_risk": bool(needs_high_risk),
            },
        )
        return {
            "actor": actor,
            "role": role,
            "permission": permission,
            "rate_limit": gate,
            "session": bool(session),
            "ip": client_ip,
            "high_risk": high_risk_gate,
        }

    return _dep
