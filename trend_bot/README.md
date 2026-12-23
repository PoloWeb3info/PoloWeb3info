# Trend Bot

Simple Binance USDT-M paper bot.

- Daily VWAP cross. Entry waits until the 15m candle closes
- The 15m close must finish at least 0.10% beyond VWAP
- The same closed candle needs a Stochastic cross: %K length 15, %K smoothing 4, %D smoothing 4
- Long needs smoothed %K to cross above %D. Short needs smoothed %K to cross below %D
- Stop at 1.5 times 15m ATR, minimum 0.35%, skip if wider than 1.25%
- New trades need at least 20M USDT quote volume
- After the fill, stop and target are rebuilt from the fill price
- Take-profit at 1R
- Previous Supertrend + EMA analysis is kept in `strategy_legacy.py`
- 0.5% risk, max 3 positions

Paper mode only. Live Binance orders stay off.
