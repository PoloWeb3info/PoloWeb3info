"""Process-local registry so Admin can control the live SpotTABot instance."""

from __future__ import annotations

from typing import Any

_BOT: Any | None = None


def register_bot(bot: Any) -> None:
    global _BOT
    _BOT = bot


def get_bot() -> Any | None:
    return _BOT


def clear_bot() -> None:
    global _BOT
    _BOT = None
