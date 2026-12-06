"""PRD §19 secure deps: authentication + RBAC + rate limit + audit."""

from __future__ import annotations

from typing import Any, Callable

from fastapi import Header, HTTPException, Request

from spot_ta_bot.admin.deps import PASSWORD
from spot_ta_bot.modules.backend_api.audit import record_api_audit
from spot_ta_bot.modules.backend_api.rate_limit import global_limiter
from spot_ta_bot.modules.backend_api.rbac import has_permission, resolve_role


def require_secure(
    permission: str,
    *,
    mutating: bool = False,
) -> Callable[..., dict[str, Any]]:
    """FastAPI dependency factory enforcing auth, RBAC, rate limit, and audit."""

    async def _dep(
        request: Request,
        x_admin_password: str | None = Header(default=None),
        x_admin_role: str | None = Header(default=None),
    ) -> dict[str, Any]:
        path = request.url.path
        method = request.method
        actor = "admin"

        if not x_admin_password or x_admin_password != PASSWORD:
            record_api_audit(
                actor="anonymous",
                method=method,
                path=path,
                permission=permission,
                ok=False,
                detail={"error": "authentication_required"},
            )
            raise HTTPException(status_code=401, detail="Authentication required")

        role = resolve_role(x_admin_role)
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
            detail={"role": role, "mutating": mutating},
        )
        return {"actor": actor, "role": role, "permission": permission, "rate_limit": gate}

    return _dep
