"""Shared admin auth + status helpers (PRD §19/§20)."""

from __future__ import annotations

import os
from typing import Any

from fastapi import Cookie, Header, HTTPException, Request

from spot_ta_bot.status_io import read_status

STATUS_PATH = os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
PASSWORD = os.getenv("ADMIN_PASSWORD") or os.getenv("CONTROL_PANEL_PASSWORD") or "change-me"
SESSION_COOKIE = "spot_ta_session"


def require_admin(
    request: Request,
    x_admin_password: str | None = Header(default=None),
    x_admin_session: str | None = Header(default=None),
    x_admin_totp: str | None = Header(default=None),
    spot_ta_session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
) -> None:
    from spot_ta_bot.modules.security_failure.auth import (
        get_session,
        ip_allowed,
        timing_safe_password_check,
        totp_enabled,
        totp_secret,
        verify_totp,
    )

    client_ip = request.client.host if request.client else None
    if not ip_allowed(client_ip):
        raise HTTPException(status_code=403, detail="ip_not_allowed")

    # Prefer established session (cookie or X-Admin-Session) over raw password header.
    session = get_session(spot_ta_session) or get_session(x_admin_session)
    if session is not None:
        return

    if not timing_safe_password_check(x_admin_password, PASSWORD):
        raise HTTPException(status_code=401, detail="Authentication required")

    if totp_enabled() and not verify_totp(totp_secret(), x_admin_totp or ""):
        raise HTTPException(status_code=401, detail="totp_required_or_invalid")


def current_status() -> dict[str, Any]:
    return read_status(STATUS_PATH) or {}
