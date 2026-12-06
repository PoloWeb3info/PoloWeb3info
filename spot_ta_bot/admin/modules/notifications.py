from __future__ import annotations

import json
import time
from pathlib import Path

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from spot_ta_bot.admin.deps import STATUS_PATH, require_admin

router = APIRouter(prefix="/api/admin/notifications", tags=["Admin: Notifications"])


def _path() -> Path:
    return Path(STATUS_PATH).with_name("notifications.json")


class NotificationIn(BaseModel):
    level: str = "info"
    message: str


@router.get("/")
async def list_notifications(_: None = Depends(require_admin)) -> dict:
    path = _path()
    items = []
    if path.is_file():
        try:
            items = json.loads(path.read_text())
        except Exception:  # noqa: BLE001
            items = []
    return {"module": "notifications", "ok": True, "items": items[-100:]}


@router.post("/")
async def add_notification(body: NotificationIn, _: None = Depends(require_admin)) -> dict:
    path = _path()
    items = []
    if path.is_file():
        try:
            items = json.loads(path.read_text())
        except Exception:  # noqa: BLE001
            items = []
    item = {"ts": time.time(), "level": body.level, "message": body.message}
    items.append(item)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(items[-500:], indent=2), encoding="utf-8")
    return {"module": "notifications", "ok": True, "item": item}
