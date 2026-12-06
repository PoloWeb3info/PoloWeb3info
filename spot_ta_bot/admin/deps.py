"""Shared admin auth + status helpers."""

from __future__ import annotations

import os
from typing import Any

from fastapi import Header, HTTPException

from spot_ta_bot.status_io import read_status

STATUS_PATH = os.getenv("STATUS_PATH") or "/opt/spot-ta-bot/data/status.json"
PASSWORD = os.getenv("ADMIN_PASSWORD") or os.getenv("CONTROL_PANEL_PASSWORD") or "change-me"


def require_admin(x_admin_password: str | None = Header(default=None)) -> None:
    if not x_admin_password or x_admin_password != PASSWORD:
        raise HTTPException(status_code=401, detail="Authentication required")


def current_status() -> dict[str, Any]:
    return read_status(STATUS_PATH) or {}
