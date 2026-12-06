# PRD §23 — Development Phases

Eight build phases for the Spot TA Bot. Live mode remains locked unless independently approved.

| Phase | Title | Focus |
|---|---|---|
| 1 | Foundation | Admin auth, database, public market data, WebSocket, scanner |
| 2 | Charting | Candles, indicators, regression/SR drawing |
| 3 | Analysis Engine | Indicators, regression, structure, MTF, signal scoring |
| 4 | Strategy Engine | EMA+RSI Pullback, Regression Reclaim, Volume Breakout, Bollinger MR |
| 5 | Risk Engine | Sizing, fees, SL/TP, daily loss limits, emergency controls |
| 6 | Execution Simulation | Paper orders, partial fills, order state, monitoring, PnL |
| 7 | Testing and Optimization | Backtest, OOS, walk-forward, live-market paper, failure tests |
| 8 | Security and Compliance | Security audit, admin permissions, API protection, legal verification, **live locked** |

## Hard rule

> Live mode remains locked unless independently approved.

Surfaces:

- Admin: `/api/admin/development-phases/` (+ catalog, coverage, live-lock)
- Engine: `development_phases_engine`
- Workflow stage: `development_phases`
