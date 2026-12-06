# PRD §2 — Main Requirements

1. Real-time Binance market data integration.
2. Automatic chart and indicator analysis.
3. Automatic Regression Trendline and Regression Channel drawing.
4. Multiple technical indicators with configurable settings.
5. Automatic Buy/Sell signal generation.
6. Signal confirmation through multiple indicators.
7. Automatic position sizing.
8. Automated Spot order execution in authorized environments.
9. Automatic Stop-loss and Take-profit management.
10. Complete Admin Panel.
11. Backtesting and Paper Trading.
12. Realized Net Profit and Performance Analytics.
13. API connection monitoring and security controls.
14. Manual control over every trading strategy.
15. **Live trading must remain disabled until applicable legal requirements are independently verified and satisfied.**

## Implementation gates (§2)

| # | Status in code |
|---|---|
| 1–7, 9–14 | Implemented for **paper / simulation** against Binance **public** market data |
| 8 | Spot execution path exists but **live orders are hard-disabled** |
| 11 | §14 Mode 1/2: historical backtest (OOS + walk-forward) and live-market paper trading |
| 15 | `LIVE_TRADING_ENABLED` defaults false; requires `LEGAL_REQUIREMENTS_VERIFIED=true` *and* still blocked in §2 until explicitly unlocked; **never auto-enabled after restart** (§14 Mode 3) |
