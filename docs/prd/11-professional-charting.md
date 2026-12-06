# PRD §4 — Professional Charting System

Interactive TradingView-style charting for Binance Spot OHLCV.

## Chart types

- Candlestick
- Line (close)
- Volume (histogram + OHLC)

## Timeframes

`1m` · `3m` · `5m` · `15m` · `30m` · `1h` · `4h` · `1d`

## Interaction & scales

Zoom in/out · Crosshair · Price scale · Time scale · Historical candle loading

## Overlays

- Indicator overlays (EMA fast/slow, Bollinger bands) from consistent historical OHLCV
- Regression channel (mid / upper / lower)
- Support and resistance lines
- Buy / Sell markers from fill history
- Entry · Stop-loss · Take-profit price lines for open position
- Trade history markers

## Closed-candle signal policy

- Confirmed signals are calculated from **closed** candles only.
- The unfinished (forming) candle may update the live chart for monitoring.
- Forming candles must **not** create confirmed signals unless `INTRABAR_STRATEGY_ENABLED` is explicitly set.
- Strategy workflow stage `candle_processing` uses the same closed-candle helper.

## Admin API

`GET /api/admin/chart-analysis/?symbol=&interval=&limit=&chart_type=`

Returns OHLCV series, overlays, markers, price lines, and `signal_policy`.
