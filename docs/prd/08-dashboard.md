# PRD Step 8 — Realtime trading dashboard

**Status:** implemented on branch `cursor/futures-ai-step8-dashboard-a013`  
**Deploy:** none (local/dashboard only until explicit unlock)

## Ships

- Login with **same env password** (`ADMIN_PASSWORD` / `CONTROL_PANEL_PASSWORD` / `DASHBOARD_PASSWORD`)
- Start / Stop trade
- Per-trade margin amount
- Margin type: **Cross / Isolated**
- Leverage control
- Signal feed (when / why / score / structure)
- Open trades with entry · SL · TP
- Chart with entry markers + SL/TP lines
- Bot activity / closed trades
- **WebSocket** realtime price + state fanout (paper demo loop)

## Run

```bash
export ADMIN_PASSWORD=...
python -m futures_ai_bot.dashboard.app
```

## Notes

- Default demo is **paper** realtime; live mode still gated by arming flags.
- No profitability promise.
