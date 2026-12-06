# PRD §2 System Architecture — A. Admin Panel

Develop the application using **independent modules**.

## Main Modules — A. Admin Panel

| # | Module | Route / API |
|---|---|---|
| 1 | Dashboard | `/` · `/api/admin/dashboard` |
| — | Trading Control Center (§3.2) | `/api/admin/trading-control` |
| 2 | Exchange API Management (§3.3) | `/api/admin/exchange-api` |
| 3 | Market Scanner (§3.4) | `/api/admin/market-scanner` |
| 4 | Chart Analysis | `/api/admin/chart-analysis` |
| 5 | Indicator Management | `/api/admin/indicators` |
| 6 | Regression Trend Engine | `/api/admin/regression` |
| 7 | Strategy Management | `/api/admin/strategy` |
| 8 | Signal Management | `/api/admin/signals` |
| 9 | Trade Management | `/api/admin/trades` |
| 10 | Risk Management | `/api/admin/risk` |
| 11 | Backtesting | `/api/admin/backtesting` |
| 12 | Paper Trading | `/api/admin/paper-trading` |
| 13 | Portfolio Management | `/api/admin/portfolio` |
| 14 | Performance Analytics | `/api/admin/performance` |
| 15 | Notifications | `/api/admin/notifications` |
| 16 | System Logs | `/api/admin/logs` |
| 17 | Security Settings | `/api/admin/security` |

Each Admin module is an independent FastAPI router under `spot_ta_bot/admin/modules/`.
