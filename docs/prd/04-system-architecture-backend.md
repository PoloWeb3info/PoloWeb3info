# PRD §2 System Architecture — B. Backend Engine

Independent backend engines (modular, configurable, scalable).

| # | Engine | Package |
|---|---|---|
| 1 | Binance Market Data Service | `engines.market_data_service` |
| 2 | WebSocket Manager | `engines.websocket_manager` |
| 3 | Technical Indicator Engine | `engines.indicator_engine` |
| 4 | Regression Analysis Engine | `engines.regression_engine` |
| 5 | Market Structure Engine | `engines.market_structure_engine` |
| 6 | Signal Scoring Engine | `engines.signal_scoring_engine` |
| 7 | Strategy Engine | `engines.strategy_engine` |
| 8 | Risk Management Engine | `engines.risk_engine` |
| 9 | Fee Calculation Engine | `engines.fee_engine` |
| 10 | Order Management Engine | `engines.order_engine` |
| 11 | Trade Monitoring Engine | `engines.trade_monitor_engine` |
| 12 | Portfolio and PnL Engine | `engines.portfolio_pnl_engine` |

Admin discovery: `GET /api/admin/backend-engines/`
