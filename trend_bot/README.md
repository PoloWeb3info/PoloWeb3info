# Trend Bot

Simple Binance USDT-M paper bot.

- Daily VWAP cross. The forming 15m candle can enter before it closes
- Price must be at least 0.10% beyond VWAP
- If the forming candle never qualified, the closed candle can still signal
- A long also needs a bullish pattern on the latest closed 1m, 2m, 3m, or 5m candles
- A short also needs a bearish pattern on one of those same timeframes
- Patterns used: engulfing, hammer or shooting star, morning or evening star, three soldiers or three crows
- Stop at 1.5 ATR, minimum 0.35%, skip if wider than 1.25%
- After the fill, stop and target are rebuilt from the fill price
- Take-profit at 1R
- Previous Supertrend + EMA analysis is kept in `strategy_legacy.py`
- 0.5% risk, max 3 positions

Paper mode only. Live Binance orders stay off.
