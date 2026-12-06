# Admin Panel — §3.2 Trading Control Center

Admin has complete control over the trading engine without modifying source code.

## Required controls

| Action | Effect |
|---|---|
| Start / Stop Scanner | Toggles `scanner_enabled` |
| Enable / Disable Strategies | Toggles `master_enabled` |
| Enable / Disable Signal Generation | Toggles `signal_strategy_enabled` |
| Enable Paper Trading | Enables paper path, clears pause |
| Pause / Resume Trading | Blocks or allows new entries |
| Cancel Pending Orders | Cancels open pending orders |
| Close Simulated Positions | Closes sim/paper position only (live refused) |
| Emergency Kill Switch | See below |
| Clear Kill Switch | Re-arms after operator review |
| Set Emergency Policy | `block_entries` · `protect_with_stops` · `close_simulated` |

## Kill Switch

Immediately:

1. Disables new entries (pause + strategies/signals/auto-execute off)
2. Cancels eligible pending **entry** orders
3. Runs the **configured emergency policy** position-safety procedure

**Does not** automatically liquidate every position. Live mode never auto-liquidates via this path; `close_simulated` applies only to simulation/paper after execution-state checks.
