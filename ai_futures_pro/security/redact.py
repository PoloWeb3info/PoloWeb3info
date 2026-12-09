"""Secret-safe logging and API sanitization — Step 8.2."""

from __future__ import annotations

import logging
import re
from typing import Any

# Keys / patterns that must never appear in logs or browser payloads.
SENSITIVE_KEY_RE = re.compile(
    r"(api[_-]?secret|api[_-]?key|password|passwd|secret|token|authorization|"
    r"private[_-]?key|session[_-]?secret|totp|seed|mnemonic|listen[_-]?key)",
    re.IGNORECASE,
)

_VALUE_PATTERNS = [
    # Bearer / raw long tokens
    re.compile(r"(?i)(bearer\s+)[A-Za-z0-9\-._~+/]+=*"),
    # Fernet ciphertext
    re.compile(r"gAAAA[A-Za-z0-9_\-]{20,}"),
    # Common hex-ish secrets 32+ chars
    re.compile(r"(?i)(api[_-]?secret|api[_-]?key|password)\s*[:=]\s*['\"]?[^\s'\"]{8,}"),
]


def redact_text(text: str) -> str:
    if not text:
        return text
    out = text
    for pat in _VALUE_PATTERNS:
        out = pat.sub(lambda m: (m.group(1) + "[REDACTED]") if m.lastindex else "[REDACTED]", out)
    return out


def sanitize_mapping(data: Any, *, depth: int = 0) -> Any:
    """Recursively strip / mask sensitive fields for API / log payloads."""
    if depth > 12:
        return "[truncated]"
    if isinstance(data, dict):
        out: dict[str, Any] = {}
        for k, v in data.items():
            key = str(k)
            if SENSITIVE_KEY_RE.search(key):
                if v in (None, "", False, True, 0):
                    out[key] = v
                elif isinstance(v, str) and len(v) <= 4:
                    out[key] = "•" * len(v)
                else:
                    out[key] = "[REDACTED]"
            else:
                out[key] = sanitize_mapping(v, depth=depth + 1)
        return out
    if isinstance(data, list):
        return [sanitize_mapping(x, depth=depth + 1) for x in data[:500]]
    if isinstance(data, str):
        return redact_text(data)
    return data


class RedactingFilter(logging.Filter):
    """Drop or mask secrets in log records before they hit handlers."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if isinstance(record.msg, str):
                record.msg = redact_text(record.msg)
            if record.args:
                if isinstance(record.args, dict):
                    record.args = sanitize_mapping(record.args)
                elif isinstance(record.args, tuple):
                    record.args = tuple(
                        redact_text(a) if isinstance(a, str) else a for a in record.args
                    )
        except Exception:
            # Never break logging from redaction
            pass
        return True


def install_redacting_filter(logger: logging.Logger | None = None) -> None:
    root = logger or logging.getLogger()
    filt = RedactingFilter()
    root.addFilter(filt)
    for handler in root.handlers:
        handler.addFilter(filt)
