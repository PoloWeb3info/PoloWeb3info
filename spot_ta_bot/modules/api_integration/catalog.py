"""PRD §17 — Official Binance Spot REST + WebSocket capability catalog.

Source of truth: https://github.com/binance/binance-spot-api-docs
"""

from __future__ import annotations

from typing import Any

OFFICIAL_DOCS = "https://github.com/binance/binance-spot-api-docs"

# Spot-only — never futures / margin trading APIs for this product.
MARKET_DATA_REST: tuple[dict[str, Any], ...] = (
    {
        "id": "exchange_information",
        "title": "Exchange Information",
        "method": "GET",
        "path": "/api/v3/exchangeInfo",
        "weight": 20,
        "auth": "none",
        "usage": "initialization_and_filters",
    },
    {
        "id": "historical_klines",
        "title": "Historical Klines",
        "method": "GET",
        "path": "/api/v3/klines",
        "weight": 2,
        "auth": "none",
        "usage": "historical_and_recovery",
    },
    {
        "id": "ticker_24h",
        "title": "24-hour Ticker",
        "method": "GET",
        "path": "/api/v3/ticker/24hr",
        "weight": 2,
        "auth": "none",
        "usage": "initialization_and_reconciliation",
    },
    {
        "id": "order_book",
        "title": "Order Book",
        "method": "GET",
        "path": "/api/v3/depth",
        "weight": 5,
        "auth": "none",
        "usage": "initialization_and_reconciliation",
    },
    {
        "id": "recent_trades",
        "title": "Recent Trades",
        "method": "GET",
        "path": "/api/v3/trades",
        "weight": 25,
        "auth": "none",
        "usage": "initialization_and_reconciliation",
    },
    {
        "id": "best_bid_ask",
        "title": "Best Bid/Ask",
        "method": "GET",
        "path": "/api/v3/ticker/bookTicker",
        "weight": 2,
        "auth": "none",
        "usage": "initialization_and_reconciliation",
    },
)

ACCOUNT_REST: tuple[dict[str, Any], ...] = (
    {
        "id": "account_information",
        "title": "Account Information",
        "method": "GET",
        "path": "/api/v3/account",
        "weight": 20,
        "auth": "signed",
        "usage": "initialization_and_reconciliation",
    },
    {
        "id": "balances",
        "title": "Balances",
        "method": "GET",
        "path": "/api/v3/account",
        "weight": 20,
        "auth": "signed",
        "note": "Balances extracted from account information balances[]",
        "usage": "initialization_and_reconciliation",
    },
    {
        "id": "commission_information",
        "title": "Commission Information",
        "method": "GET",
        "path": "/api/v3/account/commission",
        "weight": 20,
        "auth": "signed",
        "usage": "initialization_and_reconciliation",
    },
    {
        "id": "open_orders",
        "title": "Open Orders",
        "method": "GET",
        "path": "/api/v3/openOrders",
        "weight": 6,
        "auth": "signed",
        "usage": "initialization_and_reconciliation",
    },
    {
        "id": "order_status",
        "title": "Order Status",
        "method": "GET",
        "path": "/api/v3/order",
        "weight": 4,
        "auth": "signed",
        "usage": "recovery_and_reconciliation",
    },
)

EXECUTION_REST: tuple[dict[str, Any], ...] = (
    {
        "id": "new_order",
        "title": "New Order",
        "method": "POST",
        "path": "/api/v3/order",
        "weight": 1,
        "auth": "signed",
        "usage": "execution",
        "live_gated": True,
    },
    {
        "id": "cancel_order",
        "title": "Cancel Order",
        "method": "DELETE",
        "path": "/api/v3/order",
        "weight": 1,
        "auth": "signed",
        "usage": "execution",
        "live_gated": True,
    },
    {
        "id": "query_order",
        "title": "Query Order",
        "method": "GET",
        "path": "/api/v3/order",
        "weight": 4,
        "auth": "signed",
        "usage": "recovery_and_reconciliation",
    },
    {
        "id": "query_trades",
        "title": "Query Trades",
        "method": "GET",
        "path": "/api/v3/myTrades",
        "weight": 20,
        "auth": "signed",
        "usage": "recovery_and_reconciliation",
    },
    {
        "id": "supported_protective_orders",
        "title": "Supported Protective Orders",
        "method": "POST",
        "path": "/api/v3/order/oco",
        "weight": 1,
        "auth": "signed",
        "usage": "execution",
        "live_gated": True,
        "order_types": (
            "STOP_LOSS_LIMIT",
            "TAKE_PROFIT_LIMIT",
            "OCO",
            "STOP_LOSS",
            "TAKE_PROFIT",
        ),
        "note": "Protective types per official Spot docs; live placement gated",
    },
)

REALTIME_STREAMS: tuple[dict[str, Any], ...] = (
    {
        "id": "market_websocket_streams",
        "title": "Market WebSocket Streams",
        "transport": "websocket",
        "hosts": ("wss://data-stream.binance.vision", "wss://stream.binance.com:9443"),
        "streams": ("@bookTicker", "@trade", "@depth", "@kline_"),
        "usage": "realtime_market_data",
        "auth": "none",
    },
    {
        "id": "user_data_stream",
        "title": "User Data Stream",
        "transport": "websocket",
        "listen_key": "POST/PUT/DELETE /api/v3/userDataStream",
        "usage": "realtime_account_events",
        "auth": "api_key",
        "live_gated": True,
    },
    {
        "id": "account_balance_events",
        "title": "Account Balance Events",
        "transport": "websocket",
        "event": "outboundAccountPosition",
        "via": "user_data_stream",
        "usage": "realtime_account_events",
        "live_gated": True,
    },
    {
        "id": "order_execution_events",
        "title": "Order Execution Events",
        "transport": "websocket",
        "event": "executionReport",
        "via": "user_data_stream",
        "usage": "realtime_account_events",
        "live_gated": True,
    },
)

TRANSPORT_POLICY: dict[str, Any] = {
    "websocket_for": (
        "realtime_market_data",
        "account_balance_events",
        "order_execution_events",
    ),
    "rest_for": (
        "initialization",
        "recovery",
        "historical_requests",
        "reconciliation",
    ),
    "hard_rules": (
        "official_binance_spot_only",
        "do_not_poll_every_endpoint_continuously",
        "respect_request_weights_and_rate_limits",
        "live_execution_requires_legal_unlock",
    ),
    "docs": OFFICIAL_DOCS,
}


def full_catalog() -> dict[str, Any]:
    return {
        "ok": True,
        "section": "17_api_integration",
        "official_docs": OFFICIAL_DOCS,
        "spot_only": True,
        "market_data": list(MARKET_DATA_REST),
        "account": list(ACCOUNT_REST),
        "execution": list(EXECUTION_REST),
        "realtime": list(REALTIME_STREAMS),
        "transport_policy": TRANSPORT_POLICY,
    }
