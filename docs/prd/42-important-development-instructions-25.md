# PRD §25 — Important Development Instructions

Do **not** build this project as a simple RSI Buy/Sell bot.

Build a complete technical analysis and automated trading platform.

## Platform requirements

1. Regression Trend works like a real chart indicator (math, channels, trend/breakout detection, signal integration).
2. Indicators collaborate through a centralized analysis and signal engine.
3. The Admin Panel provides complete visibility and control.
4. Spot-only; never promise profitability; never optimize only for win rate.

## Priorities (ordered)

| # | Priority |
|---|---|
| 1 | Capital protection |
| 2 | Accurate indicator calculations |
| 3 | Reliable regression drawing |
| 4 | High-quality signal filtering |
| 5 | Fee-aware trading decisions |
| 6 | Reliable order-state management |
| 7 | Complete trade records |
| 8 | Transparent performance analytics |
| 9 | Strong security |
| 10 | Legal compliance |

## Evaluation (not win-rate alone)

- Net expectancy
- Profit factor
- Drawdown
- Execution costs
- Out-of-sample performance

## Final objective

Professional, modular, fully configurable Binance Spot Technical Analysis & Automated Trading Platform with a complete Admin Panel, automatic Regression Trend drawing, multi-indicator signal generation, automated risk management, Paper Trading and auditable execution infrastructure.

## Surfaces

- Admin: `/api/admin/development-instructions/` (+ catalog, evaluate, final-objective)
- Engine: `development_instructions_engine`
- Workflow stage: `development_instructions`
