"""Optional Pusher.com HTTP fanout for admin live events.

Native ``/ws/admin`` remains the primary realtime path. When
``PUSHER_APP_ID`` + ``PUSHER_KEY`` + ``PUSHER_SECRET`` (+ cluster) are set,
status/positions payloads are also triggered to a Pusher channel.

Never logs or returns the secret.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any
from urllib.parse import urlencode

import httpx


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def pusher_config(*, public: bool = True) -> dict[str, Any]:
    app_id = (os.getenv("PUSHER_APP_ID") or "").strip()
    key = (os.getenv("PUSHER_KEY") or "").strip()
    secret = (os.getenv("PUSHER_SECRET") or "").strip()
    cluster = (os.getenv("PUSHER_CLUSTER") or "ap1").strip() or "ap1"
    channel = (os.getenv("PUSHER_CHANNEL") or "spot-ta-admin").strip() or "spot-ta-admin"
    # Fanout on when credentials exist (or explicit enable).
    configured = bool(app_id and key and secret)
    enabled = configured and _env_bool("PUSHER_FANOUT_ENABLED", True)
    out: dict[str, Any] = {
        "configured": configured,
        "enabled": enabled,
        "cluster": cluster,
        "channel": channel,
        "key": key if configured else None,
        "app_id_set": bool(app_id),
        "primary": "native_ws",
        "note": "Optional fanout only — admin UI uses /ws/admin first.",
    }
    if not public:
        out["app_id"] = app_id
        out["secret_set"] = bool(secret)
    return out


def _sign(secret: str, string_to_sign: str) -> str:
    return hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256).hexdigest()


def trigger_event(event_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Fire-and-forget compatible sync trigger. Returns status without secrets."""
    cfg = pusher_config(public=False)
    if not cfg.get("enabled"):
        return {"ok": False, "skipped": True, "reason": "pusher_not_configured"}
    app_id = str(cfg.get("app_id") or "")
    key = str(cfg.get("key") or "")
    secret = (os.getenv("PUSHER_SECRET") or "").strip()
    cluster = str(cfg.get("cluster") or "ap1")
    channel = str(cfg.get("channel") or "spot-ta-admin")
    body_obj = {
        "name": event_name,
        "channels": [channel],
        "data": json.dumps(data, default=str),
    }
    body = json.dumps(body_obj, separators=(",", ":"))
    path = f"/apps/{app_id}/events"
    auth_ts = str(int(time.time()))
    body_md5 = hashlib.md5(body.encode("utf-8")).hexdigest()
    query = {
        "auth_key": key,
        "auth_timestamp": auth_ts,
        "auth_version": "1.0",
        "body_md5": body_md5,
    }
    # Canonical query string (sorted)
    qs = urlencode(sorted(query.items()))
    string_to_sign = f"POST\n{path}\n{qs}"
    query["auth_signature"] = _sign(secret, string_to_sign)
    url = f"https://api-{cluster}.pusher.com{path}?{urlencode(query)}"
    try:
        with httpx.Client(timeout=4.0) as client:
            resp = client.post(url, content=body, headers={"Content-Type": "application/json"})
        return {
            "ok": 200 <= resp.status_code < 300,
            "status_code": resp.status_code,
            "event": event_name,
            "channel": channel,
            "cluster": cluster,
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": type(exc).__name__, "event": event_name}


async def trigger_event_async(event_name: str, data: dict[str, Any]) -> dict[str, Any]:
    import asyncio

    return await asyncio.to_thread(trigger_event, event_name, data)
