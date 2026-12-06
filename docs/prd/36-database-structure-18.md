# PRD §18 — Database Structure

Use **PostgreSQL** for durable storage.

## Required tables (25)

1. `users`
2. `admin_roles`
3. `admin_permissions`
4. `bot_settings`
5. `exchange_connections`
6. `market_symbols`
7. `market_candles`
8. `indicator_values`
9. `regression_analysis`
10. `regression_drawings`
11. `market_structure`
12. `trading_strategies`
13. `strategy_parameters`
14. `trading_signals`
15. `signal_snapshots`
16. `trade_orders`
17. `trade_fills`
18. `trade_positions`
19. `risk_events`
20. `daily_performance`
21. `backtest_runs`
22. `paper_trade_accounts`
23. `system_health_logs`
24. `security_audit_logs`
25. `admin_activity_logs`

## Hard rules

| Rule | Implementation |
|---|---|
| Decimal financial precision | `NUMERIC(36, 18)` on money/qty/price columns |
| UTC timestamps | `TIMESTAMPTZ` (stored/compared in UTC) |
| Reproducibility | `source_candle_time` / `source_candle_time_ms` + `indicator_calc_version` |
| Never overwrite exchange execution | Triggers on `trade_orders` / `trade_fills` block UPDATE/DELETE of immutable exchange rows |

## Schema / admin

- Schema: `spot_ta_bot/db/schema.sql`
- Module: `spot_ta_bot/modules/database_structure/`
- Admin: `GET /api/admin/database-structure/`
- Migrate: `POST /api/admin/database-structure/migrate`
- Related: `GET /api/admin/database/`
