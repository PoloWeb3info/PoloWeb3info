"""Signed HTTP transport for Binance USDT-M Futures (stdlib)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping

SignedCaller = Callable[[str, str, dict[str, Any]], Any]


def sign_query(secret: str, params: Mapping[str, Any]) -> str:
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None}, doseq=True)
    sig = hmac.new(secret.encode("utf-8"), query.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{query}&signature={sig}" if query else f"signature={sig}"


def default_signed_call(
    method: str,
    url: str,
    *,
    api_key: str,
    body: bytes | None = None,
    timeout: float = 20.0,
) -> Any:
    headers = {
        "User-Agent": "futures-ai-bot/0.1",
        "X-MBX-APIKEY": api_key,
    }
    if body is not None:
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    req = urllib.request.Request(url, data=body, method=method.upper(), headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"http_{exc.code}:{detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"http_url_error:{exc.reason}") from exc
    if not raw:
        return {}
    return json.loads(raw)


def now_ms() -> int:
    return int(time.time() * 1000)
