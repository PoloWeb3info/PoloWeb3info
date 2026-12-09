"""Optional Pusher HTTP publisher (free-tier compatible). No paid SDK."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from typing import Any

import httpx


class PusherBridge:
    name = "pusher_bridge_v1"

    def __init__(
        self,
        *,
        app_id: str = "",
        key: str = "",
        secret: str = "",
        cluster: str = "",
    ):
        def _env(*names: str) -> str:
            for n in names:
                raw = (os.getenv(n) or "").strip().strip('"').strip("'")
                if raw:
                    return raw
            return ""

        self.app_id = (app_id or _env("app_id", "PUSHER_APP_ID")).strip()
        self.key = (key or _env("key", "PUSHER_KEY")).strip()
        self.secret = (secret or _env("secret", "PUSHER_SECRET")).strip()
        # Empty constructor default must not mask env (cluster=ap1 etc.)
        self.cluster = (cluster or _env("cluster", "PUSHER_CLUSTER") or "mt1").strip()
        self._last: dict[str, Any] | None = None

    @property
    def configured(self) -> bool:
        return bool(self.app_id and self.key and self.secret and self.cluster)

    def snapshot(self) -> dict[str, Any]:
        return {
            "ok": True,
            "engine": self.name,
            "configured": self.configured,
            "cluster": self.cluster if self.configured else None,
            "app_id_set": bool(self.app_id),
            "key_set": bool(self.key),
            "secret_set": bool(self.secret),
            "last": self._last,
            "note": "Optional fan-out only — Binance market data does not require Pusher",
        }

    def trigger(self, channel: str, event: str, data: dict[str, Any]) -> dict[str, Any]:
        if not self.configured:
            return {"ok": False, "error": "pusher_not_configured", "skipped": True}
        body_obj = {
            "name": event,
            "channels": [channel],
            "data": json.dumps(data, default=str),
        }
        body = json.dumps(body_obj, separators=(",", ":"))
        path = f"/apps/{self.app_id}/events"
        md5 = hashlib.md5(body.encode("utf-8")).hexdigest()
        auth_ts = str(int(time.time()))
        query = (
            f"auth_key={self.key}&auth_timestamp={auth_ts}&auth_version=1.0"
            f"&body_md5={md5}"
        )
        string_to_sign = f"POST\n{path}\n{query}"
        auth_sig = hmac.new(
            self.secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        url = f"https://api-{self.cluster}.pusher.com{path}?{query}&auth_signature={auth_sig}"
        try:
            with httpx.Client(timeout=15.0) as client:
                r = client.post(url, content=body, headers={"Content-Type": "application/json"})
            ok = r.status_code < 300
            self._last = {
                "ok": ok,
                "status": r.status_code,
                "channel": channel,
                "event": event,
                "ts": time.time(),
            }
            if not ok:
                return {"ok": False, "error": f"pusher_http_{r.status_code}", "body": r.text[:200]}
            return {"ok": True, "channel": channel, "event": event}
        except Exception as exc:  # noqa: BLE001
            self._last = {"ok": False, "error": str(exc), "ts": time.time()}
            return {"ok": False, "error": str(exc)}
