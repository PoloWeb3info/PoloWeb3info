# Trend Bot

Simple Binance USDT-M paper bot.

- Daily VWAP cross on the last closed 15m candle
- Close must finish at least 0.10% beyond VWAP
- Stop at 1.5 ATR, minimum 0.35%, skip if wider than 1.25%
- After the fill, stop and target are rebuilt from the fill price
- Take-profit at 1R
- Previous Supertrend + EMA analysis is kept in `strategy_legacy.py`
- 0.5% risk, max 3 positions

Paper mode only. Live Binance orders stay off.
