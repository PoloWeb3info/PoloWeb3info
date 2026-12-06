# PRD §19 — Backend and API Design

Secure **internal** backend API (not Binance exchange endpoints).

## Security controls (required on all endpoints)

| Control | Implementation |
|---|---|
| Authentication | `X-Admin-Password` |
| Role-based permissions | `X-Admin-Role` (`viewer` / `operator` / `admin`) |
| Validation | Pydantic request bodies + path/query constraints |
| Audit logging | `admin_api_audit.json` + `admin_activity_logs` |
| Rate limiting | 120 req/min, 30 mutations/min |

## Suggested endpoint surface

### Dashboard
- `GET /api/admin/dashboard`
- `GET /api/admin/performance`
- `GET /api/admin/system-health`

### Bot Control
- `POST /api/admin/bot/start-scanner`
- `POST /api/admin/bot/stop-scanner`
- `POST /api/admin/bot/pause`
- `POST /api/admin/bot/resume`
- `POST /api/admin/bot/emergency-stop`

### Indicators / Regression / Strategies / Signals / Trades / Backtests / Paper
See `spot_ta_bot/modules/backend_api/catalog.py` for the full list (29 endpoints).

## Admin meta

- `GET /api/admin/backend-api/`
- `GET /api/admin/backend-api/catalog`
- `GET /api/admin/backend-api/audit`
