"""PRD §17 — API Integration (official Binance Spot REST + WebSocket)."""

from spot_ta_bot.modules.api_integration.catalog import (
    ACCOUNT_REST,
    EXECUTION_REST,
    MARKET_DATA_REST,
    OFFICIAL_DOCS,
    REALTIME_STREAMS,
    TRANSPORT_POLICY,
    full_catalog,
)
from spot_ta_bot.modules.api_integration.client import SpotApiClient
from spot_ta_bot.modules.api_integration.engine import ApiIntegrationEngine
from spot_ta_bot.modules.api_integration.rate_limit import RateLimitConfig, RateLimiter
from spot_ta_bot.modules.api_integration.streams import StreamManager

__all__ = [
    "ACCOUNT_REST",
    "EXECUTION_REST",
    "MARKET_DATA_REST",
    "OFFICIAL_DOCS",
    "REALTIME_STREAMS",
    "TRANSPORT_POLICY",
    "ApiIntegrationEngine",
    "RateLimitConfig",
    "RateLimiter",
    "SpotApiClient",
    "StreamManager",
    "full_catalog",
]
