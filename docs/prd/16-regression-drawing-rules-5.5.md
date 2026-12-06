# PRD §5.5 — Regression Drawing Rules

The drawing engine updates on closed candles and lookback changes, draws the central regression line plus upper/lower channel boundaries, marks breakout and retest points, shows bullish/bearish/sideways labels with slope, R², and distance from baseline, and persists historical signal/drawing snapshots for review.

## Non-repainting / no future leakage

- Calculations use a **rolling historical window** of closed candles only.
- Past confirmed signals never use future candles.
- When the live channel moves as the window advances, **confirmed snapshots keep their original calculation and drawing data**.
- History is stored under `regression_history.json` (signal snapshots + drawing frames).

## Admin / chart

- Live labels: trend text, slope (normalized bps), R², distance (bps).
- Chart markers from protected history (`history_markers`).
- `GET /api/admin/regression/history` — immutable snapshots for review.
