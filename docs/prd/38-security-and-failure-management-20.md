# PRD §20 — Security and Failure Management

Security is mandatory.

## Controls (17)

| Control | Implementation |
|---|---|
| Strong Admin Authentication | Timing-safe password compare + strength policy |
| Two-Factor Authentication | TOTP (RFC 6238) via `X-Admin-Totp` when enabled |
| Role-Based Access Control | `viewer` / `operator` / `admin` (`X-Admin-Role`) |
| API Secret Encryption | Fernet at-rest (`exchange_credentials`) |
| IP Restrictions | Allowlist via store / `ADMIN_ALLOWED_IPS` |
| Secure Session Management | Token sessions + TTL |
| CSRF Protection | `X-CSRF-Token` required on mutating session requests |
| Input Validation | Pydantic bodies + path constraints |
| Database Backups | Logical dump under `data/backups/` (+ optional `pg_dump`) |
| Audit Logs | Admin API audit + DB audit tables |
| API Error Monitoring | In-memory error ring + status surfaces |
| WebSocket Reconnection | Backoff reconnect + REST fallback |
| Rate Limit Management | Admin API + Binance weight budgets |
| Clock Synchronization | Compare local UTC to Binance `serverTime` |
| Duplicate Order Protection | Unique `client_order_id` registry |
| Order Reconciliation | Startup + timeout reconcile-before-retry |
| Data Staleness Detection | Age vs `MARKET_DATA_STALE_SEC` (default 30s) |

## Critical failure rules (8)

1. Stale market data → disable new signals
2. Binance disconnect → disable new entries
3. Order timeout → reconcile before retry
4. Unverified balance → disable new entries
5. Risk calculation failure → reject trade
6. Unverified protection → emergency alert
7. After restart → reconcile orders/balances before resume
8. Never automatically enable live trading after a restart

## Surfaces

- Admin: `/api/admin/security-failure/` (+ catalog, gates, clock, backup, reconcile, totp, session, IP)
- Related: `/api/admin/security/`
- Engine: `security_failure_engine`
- Workflow stage: `security_failure` (before `admin_dashboard`)
