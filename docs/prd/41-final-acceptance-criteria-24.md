# PRD §24 — Final Acceptance Criteria

The project is not complete until all 16 criteria are satisfied.

| # | Criterion |
|---|---|
| 1 | All indicators calculate correctly |
| 2 | Regression channels draw automatically |
| 3 | Regression drawings match backend calculations |
| 4 | Confirmed historical signals do not repaint |
| 5 | Multiple timeframe analysis works correctly |
| 6 | Signals explain their entry reasoning |
| 7 | Every trade passes the Risk Engine |
| 8 | Fees and slippage are included in Net PnL |
| 9 | Paper orders support partial fills and cancellations |
| 10 | Duplicate orders are prevented |
| 11 | The Admin Panel controls all modules |
| 12 | System errors are visible to administrators |
| 13 | All actions are logged |
| 14 | Historical backtesting works without look-ahead bias |
| 15 | Paper Trading works continuously with real market data |
| 16 | **Live Trading is disabled until legal authorization and independent approval are satisfied** |

## Surfaces

- Admin: `/api/admin/acceptance-criteria/` (+ catalog, evaluate, live-gate)
- Engine: `acceptance_criteria_engine`
- Workflow stage: `acceptance_criteria`
