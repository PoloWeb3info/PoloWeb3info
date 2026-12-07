"""Admin-facing live arming status (read-only reporting; default OFF)."""

from __future__ import annotations

from typing import Any

from futures_ai_bot.config.settings import FuturesSettings, load_settings
from futures_ai_bot.security.arming import evaluate_arming


def live_arming_status(settings: FuturesSettings | None = None) -> dict[str, Any]:
    settings = settings or load_settings()
    arming = evaluate_arming(settings)
    return {
        "section": "live_arming",
        "default_off": True,
        "trading_mode": settings.trading_mode,
        "futures_live_enabled": settings.futures_live_enabled,
        "paper_limits_validated_for_live": settings.paper_limits_validated_for_live,
        "live_armed": arming.live_armed,
        "live_orders_allowed": arming.live_orders_allowed,
        "reasons": list(arming.reasons),
        "deploy_unlocked": False,
        "note": (
            "Live arming UI/status is report-only here. Orders stay blocked until "
            "trading_mode=live AND FUTURES_LIVE_ENABLED AND PAPER_LIMITS_VALIDATED_FOR_LIVE. "
            "Droplet deploy requires a separate explicit unlock."
        ),
        "honesty": settings.honesty_note,
    }
