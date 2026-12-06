# PRD §6.1 — Required Indicators

## Required

| Indicator | Defaults | Uses |
|---|---|---|
| EMA | 9 / 20 / 50 / 200 | Trend direction, pullback, MA crossover, dynamic S/R |
| RSI | Period 14 · OS 30 · OB 70 | Momentum, recovery/weakening, divergence |
| MACD | 12 / 26 / 9 | Momentum crossover, histogram strength, trend confirm |
| Bollinger | 20 · σ=2 | Volatility, band breakout, mean reversion, extension |
| ATR | 14 | Stop distance, vol filter, position risk, trailing stop |
| ADX | 14 · threshold 20 | Trend strength vs sideways |
| Volume | current · 20-MA · ratio · breakout · unusual | Volume analysis |
| VWAP | session VWAP | Price vs VWAP, intraday trend, pullback |

## Optional modules (default off)

Stochastic RSI · Supertrend · OBV · Pivot Points · Support/Resistance

## Anti-redundancy

EMA, MACD, and Supertrend can overlap on trend. Scoring keeps the first trend-family vote at full weight and scales correlated secondary votes (`trend_family_secondary_weight_scale`, default 0.25). ADX sideways regime requires non-trend confirmations.
