"""Safe .env read/update for a small allowlist of knobs."""

from __future__ import annotations

import re
from pathlib import Path

# Only these keys may be edited via the control panel.
SAFE_KEYS = frozenset(
    {
        "PAPER",
        "SYMBOL",
        "GRID_LOWER",
        "GRID_UPPER",
        "ORDER_SIZE",
        "KILL_SWITCH",
        "PAPER_START_PRICE",
    }
)

_LINE_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$")
_SYMBOL_RE = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+$")


def read_env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE_RE.match(line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def read_safe_env(path: Path) -> dict[str, str]:
    full = read_env(path)
    return {k: full[k] for k in SAFE_KEYS if k in full}


def update_env(path: Path, updates: dict[str, str]) -> dict[str, str]:
    """Update allowlisted keys in-place; preserve comments/order for other lines."""
    bad = set(updates) - SAFE_KEYS
    if bad:
        raise ValueError(f"unsafe keys refused: {sorted(bad)}")

    cleaned: dict[str, str] = {}
    for key, value in updates.items():
        val = str(value).strip()
        if key == "PAPER":
            low = val.lower()
            if low not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
                raise ValueError("PAPER must be true/false")
            cleaned[key] = "true" if low in {"true", "1", "yes", "on"} else "false"
        elif key == "KILL_SWITCH":
            low = val.lower()
            if low not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
                raise ValueError("KILL_SWITCH must be true/false")
            cleaned[key] = "true" if low in {"true", "1", "yes", "on"} else "false"
        elif key == "SYMBOL":
            sym = val.upper().replace("-", "/").replace("_", "/")
            if "/" not in sym:
                # bare BTCUSDT style
                from .markets import binance_to_ccxt

                sym = binance_to_ccxt(sym)
            if not _SYMBOL_RE.match(sym):
                raise ValueError("SYMBOL must look like BTC/USDT")
            cleaned[key] = sym
        elif key in {"GRID_LOWER", "GRID_UPPER", "ORDER_SIZE", "PAPER_START_PRICE"}:
            num = float(val)
            if num <= 0:
                raise ValueError(f"{key} must be positive")
            cleaned[key] = val
        else:
            cleaned[key] = val

    if "GRID_LOWER" in cleaned or "GRID_UPPER" in cleaned:
        current = read_env(path)
        lower = float(cleaned.get("GRID_LOWER", current.get("GRID_LOWER", "0")))
        upper = float(cleaned.get("GRID_UPPER", current.get("GRID_UPPER", "0")))
        if upper <= lower:
            raise ValueError("GRID_UPPER must be greater than GRID_LOWER")

    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        lines = path.read_text(encoding="utf-8").splitlines()
    else:
        lines = []

    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        m = _LINE_RE.match(stripped) if stripped and not stripped.startswith("#") else None
        if m and m.group(1) in cleaned:
            key = m.group(1)
            new_lines.append(f"{key}={cleaned[key]}")
            seen.add(key)
        else:
            new_lines.append(line)

    for key, value in cleaned.items():
        if key not in seen:
            new_lines.append(f"{key}={value}")

    text = "\n".join(new_lines)
    if text and not text.endswith("\n"):
        text += "\n"
    path.write_text(text, encoding="utf-8")
    return read_safe_env(path)
