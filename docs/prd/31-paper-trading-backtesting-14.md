# PRD §14 — Paper Trading and Backtesting

The system has **three distinct modes**. Official performance is never reported from an in-sample optimization pass.

## Mode 1 — Historical Backtesting

| Capability | Implementation |
|---|---|
| Historical OHLCV | `run_historical_backtest` / admin `POST /api/admin/backtesting/run` |
| Historical indicator calculations | Analysis engine on sliding windows |
| Regression channel reconstruction | Regression engine per bar window |
| Realistic fees | Execution fee rate + Mode 1 assumptions |
| Spread and slippage simulation | Book mid ± spread; adverse slippage bps |
| Partial fill assumptions | Large notionals fill at `partial_fill_fraction` |
| Out-of-sample testing | Last `oos_fraction` (default 30%) held out; **reported metrics = OOS only** |
| Walk-forward | Contiguous folds; each fold’s test segment evaluated separately |

**Hard rule:** Do not optimize parameters on the entire historical dataset and then report performance on the same dataset. The API rejects `optimize_on_full_then_report=true`.

## Mode 2 — Live Market Paper Trading

| Capability | Notes |
|---|---|
| Real Binance market data | Public REST/WS feeds |
| Simulated order execution | Ledger fills; no live exchange orders |
| Simulated balance / commission / positions | `ExecutionEngine` portfolio |
| Full trade analytics | Portfolio/PnL + performance modules |

Default product path. `trading_mode=simulation|paper`.

## Mode 3 — Live Trading

| Gate | Behavior |
|---|---|
| Disabled by default | `LIVE_TRADING_ENABLED` defaults false |
| Legal / compliance | Requires `LEGAL_REQUIREMENTS_VERIFIED=true` |
| Explicit authorized config | Also requires `PRD2_ALLOW_LIVE_UNLOCK` (+ API keys) |
| Never auto-enable after restart | No durable promote; each boot re-reads env; live stays blocked unless all gates remain explicitly set |

## Testing requirements (progress tracked)

1. Minimum 6–12 months of historical data where available  
2. Separate out-of-sample period  
3. Walk-forward testing  
4. ≥ 200 simulated trade observations (initial target)  
5. ≥ 30 days of Paper Trading  
6. Stress regimes: crash, low-volume, high-volatility  

Admin: `/api/admin/trading-modes/` · `/api/admin/trading-modes/testing` · workflow stage `trading_modes`.
