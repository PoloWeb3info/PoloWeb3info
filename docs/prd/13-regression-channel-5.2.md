# PRD §5.2 — Automatic Regression Channel Drawing

Three-line channel that follows the central OLS regression trendline.

## Lines

1. Upper Regression Channel — `ŷ + upper_deviation · σ`  
2. Middle Regression Trendline — `ŷ = b₀ + b₁x`  
3. Lower Regression Channel — `ŷ − lower_deviation · σ`

`σ` is the residual standard deviation of the lookback window.

## Defaults

| Setting | Value |
|---------|-------|
| Upper Deviation | 2.0 |
| Lower Deviation | 2.0 |
| Lookback | 100 candles |
| Source | Close |

## Admin controls

- Enable / Disable Regression Channel
- Change Lookback
- Change Upper Deviation
- Change Lower Deviation
- Change Source
- Change Timeframe
- Change Line Visibility
- Change Channel Visibility
- Enable / Disable Regression Signals

Persisted to `regression_settings.json` and hot-applied to the running bot.

## API

- `GET /api/admin/regression/` — drawings + controls  
- `GET /api/admin/regression/settings`  
- `POST /api/admin/regression/settings` — save admin controls  
