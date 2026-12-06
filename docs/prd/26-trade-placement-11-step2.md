# PRD §11 Step 2 — Signal Creation

After Market Detection (§11 Step 1), the Signal Engine creates a **BUY candidate**.

This is **not** an order. Example shape (illustrative — not a live market signal):

| Field | Example |
|-------|---------|
| Symbol | BTCUSDT |
| Direction | BUY |
| Strategy | Regression Pullback |
| Signal Score | 86/100 |
| Timeframe | 5m |
| Signal Status | Qualified |

## Rules

- Score / status come from §9.1 classification (Strong / Qualified / Reject)
- Strategy name comes from §10 winner (e.g. Regression Pullback for channel reclaim)
- Candidate is persisted for audit; `places_order=false`
- Execution still requires later §11 steps + §9.2 mandatory gates

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/signal-creation` | Live / latest BUY candidate |
| `GET /api/admin/trade-placement/candidates` | Candidate history |

## Workflow stage

`signal_creation` (after `signal_generation`, before `signal_confirmation`)
