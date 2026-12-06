# PRD §17 — API Integration

Official **Binance Spot** REST and WebSocket APIs only.

Source: https://github.com/binance/binance-spot-api-docs

## Transport policy

| Transport | Use for |
|---|---|
| WebSocket | Realtime market data, account balance events, order execution events |
| REST | Initialization, recovery, historical requests, reconciliation |

Do **not** poll every endpoint continuously. Respect request weights and rate limits.

## Market data (REST)

| Capability | Endpoint |
|---|---|
| Exchange Information | `GET /api/v3/exchangeInfo` |
| Historical Klines | `GET /api/v3/klines` |
| 24-hour Ticker | `GET /api/v3/ticker/24hr` |
| Order Book | `GET /api/v3/depth` |
| Recent Trades | `GET /api/v3/trades` |
| Best Bid/Ask | `GET /api/v3/ticker/bookTicker` |

## Account (signed REST)

| Capability | Endpoint |
|---|---|
| Account Information | `GET /api/v3/account` |
| Balances | from `account.balances[]` |
| Commission Information | `GET /api/v3/account/commission` |
| Open Orders | `GET /api/v3/openOrders` |
| Order Status | `GET /api/v3/order` |

## Execution (signed REST, live-gated)

| Capability | Endpoint |
|---|---|
| New Order | `POST /api/v3/order` |
| Cancel Order | `DELETE /api/v3/order` |
| Query Order | `GET /api/v3/order` |
| Query Trades | `GET /api/v3/myTrades` |
| Protective Orders | `STOP_LOSS(_LIMIT)`, `TAKE_PROFIT(_LIMIT)`, `OCO` |

Live placement stays blocked until legal unlock (`LIVE_TRADING_ENABLED` + `LEGAL_REQUIREMENTS_VERIFIED` + `PRD2_ALLOW_LIVE_UNLOCK`).

## Realtime (WebSocket)

| Capability | Notes |
|---|---|
| Market WebSocket Streams | `@bookTicker`, `@trade` (+ depth/kline) |
| User Data Stream | listenKey — live-gated |
| Account Balance Events | `outboundAccountPosition` |
| Order Execution Events | `executionReport` |

## Admin API

- `GET /api/admin/api-integration/`
- `GET /api/admin/api-integration/catalog`
- `GET /api/admin/api-integration/coverage`
- `GET /api/admin/api-integration/rate-limit`
- `GET /api/admin/api-integration/market-init`
- `GET /api/admin/api-integration/probe/market`
- `GET /api/admin/api-integration/probe/account`
- `GET /api/admin/api-integration/probe/execution`
- `POST /api/admin/api-integration/streams/market`
- `POST /api/admin/api-integration/streams/user`

## Modules

- `spot_ta_bot/modules/api_integration/`
- Backend engine: `api_integration_engine`
- Workflow stage: `api_integration`
