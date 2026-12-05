"""Safe .env read/update for allowlisted knobs + API secrets."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

# Non-secret knobs editable via the control panel.
SAFE_KEYS = frozenset(
    {
        "PAPER",
        "SYMBOL",
        "GRID_LOWER",
        "GRID_UPPER",
        "ORDER_SIZE",
        "MAX_POSITION",
        "KILL_SWITCH",
        "PAPER_START_PRICE",
        "PAPER_BASE_BALANCE",
        "PAPER_QUOTE_BALANCE",
        "STRATEGY",
        "MARKET_SOURCE",
        "VOLUME_GEN",
        "VOLUME_GEN_MAX_SPREAD_PCT",
        "VOLUME_GEN_MIN_INTERVAL_SEC",
        "VOLUME_GEN_SIDE_MODE",
        "VOLUME_GEN_ORDER_SIZE",
        "POLL_INTERVAL_SEC",
        "MM_GAMMA",
        "MM_KAPPA",
        "MM_TAU",
        "MM_MAKER_FEE",
        "MM_MIN_EDGE",
        "MM_QUOTE_LEVELS",
        "MM_ORDER_SIZE",
        "MM_MAX_INVENTORY",
        "MM_TICK_SIZE",
        "MM_TARGET_INV_FRAC",
        "MM_REQUOTE_BPS",
        "MM_LEVEL_SPACING_BPS",
        "MM_SOFT_STOP_BPS",
        "MM_HARD_STOP_BPS",
        "MAX_DAILY_LOSS_USDT",
        "PEAK_TRAIL_LOSS_USDT",
        "MAX_OPEN_ORDERS",
    }
)

# Writable but never returned in cleartext via API.
SECRET_KEYS = frozenset(
    {
        "BINANCE_API_KEY",
        "BINANCE_API_SECRET",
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


def mask_secret(value: str | None) -> str:
    if not value:
        return ""
    if len(value) <= 8:
        return "••••••••"
    return f"{value[:4]}…{value[-4:]}"


def secrets_status(path: Path) -> dict[str, Any]:
    """Public status for API keys — never includes full secrets."""
    full = read_env(path)
    key = full.get("BINANCE_API_KEY", "").strip()
    secret = full.get("BINANCE_API_SECRET", "").strip()
    return {
        "has_api_key": bool(key),
        "has_api_secret": bool(secret),
        "keys_ready": bool(key and secret),
        "api_key_hint": mask_secret(key) if key else "",
        "api_secret_hint": "••••••••" if secret else "",
    }


def read_safe_env(path: Path) -> dict[str, str]:
    full = read_env(path)
    return {k: full[k] for k in SAFE_KEYS if k in full}


def update_env(path: Path, updates: dict[str, str]) -> dict[str, str]:
    """Update allowlisted keys in-place; preserve comments/order for other lines."""
    allowed = SAFE_KEYS | SECRET_KEYS
    bad = set(updates) - allowed
    if bad:
        raise ValueError(f"unsafe keys refused: {sorted(bad)}")

    cleaned: dict[str, str] = {}
    for key, value in updates.items():
        val = str(value).strip()
        if key in SECRET_KEYS:
            # Empty allowed only via clear_api_keys(); normal saves require non-empty.
            if val:
                if "…" in val or "•" in val or val.lower() in {"null", "undefined", "changeme"}:
                    raise ValueError(f"{key} looks invalid")
                cleaned[key] = val
            else:
                cleaned[key] = ""
            continue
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
        elif key == "VOLUME_GEN":
            low = val.lower()
            if low not in {"true", "false", "1", "0", "yes", "no", "on", "off"}:
                raise ValueError("VOLUME_GEN must be true/false")
            cleaned[key] = "true" if low in {"true", "1", "yes", "on"} else "false"
        elif key == "STRATEGY":
            low = val.lower()
            if low in {"mm", "as", "avellaneda", "maker"}:
                low = "market_maker"
            if low not in {"market_maker", "grid", "volume_gen"}:
                raise ValueError("STRATEGY must be market_maker, grid, or volume_gen")
            cleaned[key] = low
        elif key == "MARKET_SOURCE":
            low = val.lower()
            if low not in {"spot", "alpha"}:
                raise ValueError("MARKET_SOURCE must be spot or alpha")
            cleaned[key] = low
        elif key == "VOLUME_GEN_SIDE_MODE":
            low = val.lower()
            if low not in {"buy", "sell", "alternate"}:
                raise ValueError("VOLUME_GEN_SIDE_MODE must be buy, sell, or alternate")
            cleaned[key] = low
        elif key == "SYMBOL":
            sym = val.upper().replace("-", "/").replace("_", "/")
            if "/" not in sym:
                from .markets import binance_to_ccxt

                sym = binance_to_ccxt(sym)
            if not _SYMBOL_RE.match(sym):
                raise ValueError("SYMBOL must look like BTC/USDT")
            cleaned[key] = sym
        elif key in {
            "GRID_LOWER",
            "GRID_UPPER",
            "ORDER_SIZE",
            "MAX_POSITION",
            "PAPER_START_PRICE",
            "PAPER_QUOTE_BALANCE",
            "VOLUME_GEN_MAX_SPREAD_PCT",
            "VOLUME_GEN_MIN_INTERVAL_SEC",
            "VOLUME_GEN_ORDER_SIZE",
            "POLL_INTERVAL_SEC",
            "MM_ORDER_SIZE",
            "MM_MAX_INVENTORY",
            "MM_TICK_SIZE",
            "MM_GAMMA",
            "MM_KAPPA",
            "MM_TAU",
            "MM_MAKER_FEE",
            "MM_MIN_EDGE",
            "MAX_DAILY_LOSS_USDT",
        }:
            num = float(val)
            if num <= 0:
                raise ValueError(f"{key} must be positive")
            cleaned[key] = val
        elif key in {"MM_QUOTE_LEVELS", "MAX_OPEN_ORDERS"}:
            num = int(float(val))
            if num < 1:
                raise ValueError(f"{key} must be >= 1")
            cleaned[key] = str(num)
        elif key == "PAPER_BASE_BALANCE":
            num = float(val)
            if num < 0:
                raise ValueError("PAPER_BASE_BALANCE must be >= 0")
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
    # Never return secret values
    return read_safe_env(path)


def clear_api_keys(path: Path) -> dict[str, Any]:
    """Remove Binance API credentials from .env (does not return secrets)."""
    update_env(path, {"BINANCE_API_KEY": "", "BINANCE_API_SECRET": ""})
    return secrets_status(path)
