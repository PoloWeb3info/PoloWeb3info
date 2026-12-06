"""PRD §17 — API Integration engine (catalog + REST + WS coverage)."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.engines.websocket_manager import WebSocketManager
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.api_integration.catalog import TRANSPORT_POLICY, full_catalog
from spot_ta_bot.modules.api_integration.client import SpotApiClient
from spot_ta_bot.modules.api_integration.rate_limit import RateLimiter
from spot_ta_bot.modules.api_integration.streams import StreamManager
from spot_ta_bot.security import security_state


class ApiIntegrationEngine:
    name = "API Integration"
    engine_id = "api_integration_engine"
    section = "17_api_integration"

    def __init__(
        self,
        public: BinancePublicClient | None = None,
        market_ws: WebSocketManager | None = None,
        limiter: RateLimiter | None = None,
    ) -> None:
        self.limiter = limiter or RateLimiter()
        self.client = SpotApiClient(public=public, limiter=self.limiter)
        self.streams = StreamManager(market_ws=market_ws)

    def evaluate(self, symbol: str = "BTC/USDT") -> dict[str, Any]:
        """Workflow snapshot — catalog + coverage + rate-limit policy; no continuous poll."""
        sec = security_state()
        # Ensure market WS is preferred for realtime (do not REST-poll here).
        market = self.streams.ensure_market_streams(symbol)
        return {
            "ok": True,
            "section": self.section,
            "engine": self.engine_id,
            "spot_only": True,
            "symbol": symbol,
            "transport_policy": TRANSPORT_POLICY,
            "coverage": {
                "rest": self.client.coverage(),
                "realtime": self.streams.coverage(),
            },
            "rate_limit": self.limiter.as_dict(),
            "market_streams": {
                "ok": market.get("ok"),
                "connected": (market.get("status") or {}).get("connected"),
                "running": (market.get("status") or {}).get("running"),
            },
            "user_data_stream": self.streams.user_status(),
            "live_orders_allowed": sec.live_orders_allowed,
            "live_block_reason": sec.reason,
            "hard_rules": list(TRANSPORT_POLICY.get("hard_rules") or ()),
            "official_docs": TRANSPORT_POLICY.get("docs"),
            "note": (
                "WebSocket for realtime market/account events; "
                "REST for init, recovery, historical, reconciliation only."
            ),
        }

    def status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "ok": True,
            "section": self.section,
            "client": self.client.as_dict(),
            "streams": self.streams.as_dict(),
            "catalog": full_catalog(),
        }

    def admin_overview(self, symbol: str = "BTC/USDT") -> dict[str, Any]:
        cat = full_catalog()
        return {
            "ok": True,
            "module": "api_integration",
            "section": self.section,
            "title": "API Integration",
            "spot_only": True,
            "official_docs": cat["official_docs"],
            "transport_policy": cat["transport_policy"],
            "market_data": cat["market_data"],
            "account": cat["account"],
            "execution": cat["execution"],
            "realtime": cat["realtime"],
            "coverage": {
                "rest": self.client.coverage(),
                "realtime": self.streams.coverage(),
            },
            "rate_limit": self.limiter.as_dict(),
            "client": self.client.as_dict(),
            "streams": self.streams.as_dict(),
            "live_gate": {
                "live_orders_allowed": security_state().live_orders_allowed,
                "reason": security_state().reason,
                "execution_gated": True,
                "user_data_stream_gated": True,
            },
            "actions": [
                "catalog",
                "market_init_snapshot",
                "probe_market",
                "probe_account",
                "ensure_market_streams",
                "start_user_data_stream",
            ],
            "symbol": symbol,
            "features": [
                "official_binance_spot_rest_only",
                "official_binance_spot_websocket_only",
                "exchange_information",
                "historical_klines",
                "ticker_24h",
                "order_book",
                "recent_trades",
                "best_bid_ask",
                "account_information",
                "balances",
                "commission_information",
                "open_orders",
                "order_status",
                "new_order_live_gated",
                "cancel_order_live_gated",
                "query_order",
                "query_trades",
                "supported_protective_orders",
                "market_websocket_streams",
                "user_data_stream_live_gated",
                "account_balance_events",
                "order_execution_events",
                "rate_limit_aware",
                "no_continuous_rest_polling_for_realtime",
            ],
            "hard_rule": "websocket_realtime_rest_init_recovery_history_reconcile",
            "note": (
                "Use official Binance Spot REST and WebSocket APIs only. "
                "Do not poll every endpoint continuously without considering rate limits."
            ),
        }
