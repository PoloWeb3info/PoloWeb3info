# PRD §10 — Strategy Management

Separate Strategy Management page with four initial strategies. Each has enable/disable, timeframes, indicator parameters, entry/exit conditions, minimum signal score, risk/reward, historical performance, and paper-trading statistics.

## Strategies

| ID | Name |
|----|------|
| `strategy_a_ema_rsi_pullback` | Strategy A — EMA + RSI Pullback |
| `strategy_b_regression_channel_reclaim` | Strategy B — Regression Channel Reclaim |
| `strategy_c_volume_breakout_retest` | Strategy C — Volume Breakout and Retest |
| `strategy_d_bollinger_mean_reversion` | Strategy D — Bollinger Mean Reversion |

## Dedupe

Only **one** primary strategy may emit BUY contributions for a market event (`single_winner`). Additional valid setups are recorded as suppressed — they must not open multiple orders for the same event.

## Pipeline

Evaluate A–D → pick winner → submit to §9 Signal Engine → §9.1 score (must meet strategy `min_signal_score`) → §9.2 mandatory gates.

## Persistence

`strategies.json` beside `STATUS_PATH`.

## API

| Method | Path | Purpose |
|--------|------|---------|
| GET | `/api/admin/strategy/` | Catalog + controls + features |
| GET | `/api/admin/strategy/catalog` | Strategy catalog |
| PUT | `/api/admin/strategy/catalog` | Save catalog |
| GET | `/api/admin/strategy/evaluate` | Live evaluate A–D |
| GET/POST | `/api/admin/strategy/{{id}}` | Read / patch one |
| POST | `/api/admin/strategy/{{id}}/enable` | Enable/disable |

Admin UI: **Strategy Management** nav → card grid for A–D.
