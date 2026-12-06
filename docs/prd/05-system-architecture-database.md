# PRD §2 System Architecture — C. Database

| Component | Role |
|---|---|
| **PostgreSQL** | Durable storage |
| **Redis** | Temporary market data + job coordination |
| Historical candle storage | `candles` table |
| Signal history | `signals` table |
| Order and trade history | `orders`, `trades` tables |
| Strategy configuration | `strategy_config` table (+ Redis mirror) |
| Audit logs | `audit_logs` table |

Admin: `GET /api/admin/database/`
