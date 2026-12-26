"""Minimal HTTP helpers (stdlib) for public fapi calls."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping


JsonGetter = Callable[[str], Any]


def default_json_get(url: str, *, timeout: float = 20.0) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "futures-ai-bot/0.1"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        raise RuntimeError(f"http_{exc.code}:{detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"http_url_error:{exc.reason}") from exc
    return json.loads(body)


def build_url(base: str, path: str, params: Mapping[str, Any] | None = None) -> str:
    root = base.rstrip("/")
    suffix = path if path.startswith("/") else f"/{path}"
    if not params:
        return f"{root}{suffix}"
    query = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    return f"{root}{suffix}?{query}"
