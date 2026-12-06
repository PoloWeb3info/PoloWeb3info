# PRD §5.3 — Automatic Regression Trend Analysis

Classifies the regression regime as **bullish**, **bearish**, or **sideways**.

## Rules

### Bullish Regression
- Positive **normalized** slope (above configurable threshold)
- Price generally above the regression baseline
- Sufficient trend fit (R² ≥ threshold)
- No major bearish market-regime confirmation

### Bearish Regression
- Negative **normalized** slope
- Price generally below the regression baseline
- Sufficient trend fit

### Sideways Regression
- Normalized slope near zero / low directional strength
- Price fluctuates around the regression baseline

## Normalization

Do **not** classify on raw slope alone.

| Mode | Meaning |
|------|---------|
| `price_bps` (default) | slope / price × 10 000 (bps per bar) |
| `atr` | slope / ATR |

Configurable thresholds: `min_slope_norm`, `sideways_slope_norm`, `min_r_squared`, `baseline_bias_frac`, `major_bearish_regime_bps`.

## Workflow

Stage 5 computes OLS + initial classification. After market structure (stage 6), classification is refined with regime confirmation via `refine_regression_with_market_regime`.
