# PRD §15 — Admin Signal Management Page

Dedicated admin page and API for inspecting trading signals end-to-end.

## Display fields

Signal ID · Symbol · Strategy · Direction · Timeframe · Signal Score · Regression Direction · Regression Slope · RSI · EMA Status · MACD Status · Volume Status · Market Structure · Expected Entry · Expected Stop-loss · Expected Take-profit · Expected Net Reward · Signal Created Time · Signal Expiry · Signal Status

## Statuses

Detected · Analyzing · Qualified · Rejected · Paper Executed · Expired · Cancelled

## Decision inspect

`GET /api/admin/signal-management/signals/{{id}}/decision` returns why a signal was accepted or rejected (mandatory failures, scoring classification, fee gate).

## Immutability + audit

- After **Paper Executed**, core historical fields are immutable.
- Admin cancel/expire/edit attempts on executed signals are **rejected** and **logged**.
- Annotate is allowed and always written to the change log + audit file.
- No silent rewrites: every mutation requires a note.

## Endpoints

| Method | Path |
|---|---|
| GET | `/api/admin/signal-management/` |
| GET | `/api/admin/signal-management/signals` |
| GET | `/api/admin/signal-management/signals/{{id}}` |
| GET | `/api/admin/signal-management/signals/{{id}}/decision` |
| GET | `/api/admin/signal-management/audit` |
| POST | `/api/admin/signal-management/signals/{{id}}/change` |

UI: Admin nav **Signal Management** (table + decision pane).
