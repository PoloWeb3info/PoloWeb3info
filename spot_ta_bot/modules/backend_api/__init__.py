"""PRD §19 — Backend and API Design."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.modules.backend_api.catalog import (
    HARD_RULES,
    SECURITY_CONTROLS,
    SUGGESTED_ENDPOINTS,
    full_catalog,
)

__all__ = [
    "HARD_RULES",
    "SECURITY_CONTROLS",
    "SUGGESTED_ENDPOINTS",
    "BackendApiEngine",
    "full_catalog",
]


def __getattr__(name: str) -> Any:
    if name == "BackendApiEngine":
        from spot_ta_bot.modules.backend_api.engine import BackendApiEngine

        return BackendApiEngine
    raise AttributeError(name)
