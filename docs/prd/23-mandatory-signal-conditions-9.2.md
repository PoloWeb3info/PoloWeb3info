# PRD §9.2 — Mandatory Signal Conditions

Hard gates that must all pass **before** an executable BUY candidate is generated. Spot-only: never opens shorts.

## Conditions (all required)

1. Required higher timeframe confirmation must pass.
2. At least one primary strategy setup must be valid.
3. Regression analysis must not be invalid or based on insufficient data.
4. Spread and liquidity filters must pass.
5. Expected Net Profit must be positive after estimated fees and slippage.
6. Risk/Reward must meet the configured minimum.
7. Available balance must be sufficient.
8. No conflicting open position or entry order may exist.
9. Daily loss limit must not have been reached.
10. Execution mode and legal authorization must permit the requested action.

## Identity & retention

- Every signal receives a unique `signal_id` (`sig_<hex>`).
- A complete **analysis snapshot** (indicators, regression, market microstructure, MTF, scoring) is retained with the signal (`signal_snapshots.json`).

## Pipeline placement

§9 Signal Engine → §9.1 Scoring → **§9.2 Mandatory gates** → Strategy confirm (requires `executable_buy_candidate`).

Failed gates demote BUY to `hold` / `allow_trade=false`. Score alone never authorizes a trade.

## API

| Endpoint | Purpose |
|----------|---------|
| `GET /api/admin/signals/mandatory` | Condition catalog + live gate status |
| `GET /api/admin/signals/snapshots` | Retained analysis snapshots |
| `GET /api/admin/signals/` | Includes §9.2 features + config |
