# PRD §16 — Trade Management Page

Complete Trade Management interface for open, pending, completed, cancelled, rejected, and partial-fill activity.

## Display

| Section | Content |
|---|---|
| Open Positions | Live sim position with mark price |
| Pending Orders | Resting entries / protective orders |
| Completed Trades | Realized completions (net PnL) |
| Cancelled Orders | Admin/timeout cancellations |
| Rejected Orders | Risk/fee/gate refusals |
| Partial Fills | Partial execution rows |

**Fields:** Entry Price · Average Entry Price · Current Price · Position Quantity · Stop-loss · Take-profit · Gross PnL · Net PnL · Total Commission · Strategy Name · Entry Reason · Exit Reason

## Actions

| Action | Permission | Notes |
|---|---|---|
| View Trade Details | read | |
| Cancel Pending Entry | cancel_pending | Audited note required |
| Pause New Entries | pause_entries | Audited note required |
| Request Simulated Exit | sim_exit | Live exit refused |
| View Chart | read | Links Chart Analysis |
| View Signal Snapshot | read | From signal snapshot store |
| Export Trade History | export | JSON/CSV |

## Safety

Administrative actions must follow permissions and produce audit records (`trade_management_audit.json`). Mutating actions require an audit note.

## API

- `GET /api/admin/trades/`
- `GET /api/admin/trades/details/{{id}}`
- `GET /api/admin/trades/export?fmt=csv|json`
- `GET /api/admin/trades/audit`
- `POST /api/admin/trades/action`
