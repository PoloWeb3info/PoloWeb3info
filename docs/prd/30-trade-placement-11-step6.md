# PRD §11 Step 6 — Fill Confirmation

After Order Placement (§11 Step 5), wait for **actual Binance execution events** (simulation: ledger fill stream).

## Record

| Field | Description |
|-------|-------------|
| Actual filled quantity | Qty received from the execution event |
| Average fill price | VWAP / avg fill from the event |
| Commission | Fee amount |
| Commission asset | Fee currency (e.g. USDT) |
| Execution time | Event timestamp |
| Order status | NEW / PARTIALLY_FILLED / FILLED / CANCELED / … |

## Hard rule

**A submitted order is not a completed trade.**

`trade_completed` is true only after a confirmed fill event with filled quantity and price. Resting/pending submits remain `submitted_only`.

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/fill-confirmation` | Live / latest confirmation |
| `GET /api/admin/trade-placement/fill-confirmations` | Confirmation history |

## Workflow stage

`fill_confirmation` (after `paper_or_authorized_execution`, before `trade_monitoring`)
