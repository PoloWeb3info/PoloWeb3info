# Admin Panel — §3.1 Main Dashboard

Professional, responsive Admin Panel with a clean financial trading interface.  
Administrator controls the bot without modifying source code.

## Account Overview

Displayed on the Main Dashboard (`/` · `/api/admin/dashboard`):

| Field | Source |
|---|---|
| Initial Capital | Portfolio starting capital (sim) |
| Current Simulated Equity | Mark-to-market equity |
| Available Balance | Free quote (USDT) cash |
| Locked Balance | Open position market value |
| Active Positions | Count of open spot positions |
| Total Trades | Closed round-trips (sell fills) |
| Total Buy Orders | Buy fill count |
| Total Sell Orders | Sell fill count |

Live trading remains gated; values reflect simulation / paper ledger until legal unlock.
