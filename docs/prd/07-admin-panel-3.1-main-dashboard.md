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

## Performance

| Field | Definition |
|---|---|
| Total Realized Net PnL | Sum of closed-trade net PnL |
| Unrealized PnL | Open position mark-to-market vs entry |
| Daily / Weekly / Monthly PnL | Realized PnL of closes in last 24h / 7d / 30d |
| Total Trading Fees | Cumulative fees paid |
| Win Rate | Winning closes / closed trades |
| Profit Factor | Gross wins / \|gross losses\| |
| Maximum Drawdown | Peak-to-trough equity drawdown % |

## System Status

Separate indicator per service (`ok` / `degraded` / `error` / `unknown` / `info`):

- Binance API Status
- Market Data Status
- WebSocket Status
- Scanner Status
- Indicator Engine Status
- Regression Engine Status
- Strategy Engine Status
- Risk Engine Status
- Execution Mode
- Last Successful Data Update

Live trading remains gated; values reflect simulation / paper ledger until legal unlock.
