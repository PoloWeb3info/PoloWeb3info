# PRD §5.1 — Linear Regression Trendline

Advanced auto-drawing regression engine (not a static two-point stub).

## Defaults

| Setting | Value |
|---------|-------|
| Source | Close |
| Lookback | 100 candles |
| Timeframes | 5m · 15m · 1h |
| Calculation | Least Squares Linear Regression |

## Formula

ŷ = b₀ + b₁x

- ŷ — predicted trend value  
- b₀ — intercept  
- b₁ — regression slope  
- x — candle index within the lookback window (`0 … n−1`, oldest→newest)

## Engine outputs

- Regression Slope (b₁)
- Regression Intercept (b₀)
- Regression Line (full point series for auto-drawing)
- Trend Direction (`up` / `down` / `flat`)
- R-Squared
- Residual Standard Deviation
- Distance between price (source) and regression line (absolute, %, bps)

## Determinism

The same candle source, lookback window, and indexing are used for:

1. Chart overlay drawings  
2. Signal / strategy generation  
3. Admin regression API multi-timeframe drawings  

Confirmed signals continue to use **closed candles** unless `INTRABAR_STRATEGY_ENABLED`.

## Continuous update

Every bot cycle recomputes OLS on the latest closed window and refreshes drawings — not a one-shot static line.

## Admin

`GET /api/admin/regression/?symbol=&interval=&lookback=&source=`
