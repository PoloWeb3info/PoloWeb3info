# Trend Bot

Simple Binance USDT-M bot.

- The coin list is the top 50 gainers and top 50 losers with at least 10M USDT of 24h volume, plus any open trade
- The chart shows candles. Zoom stays put until the coin or timeframe changes
- No signal opens a trade by itself
- A later signal calls `Engine.open_from_signal(coin, side, entry, stop, take)`. Nothing in the live loop calls it
- That entry checks size, the exchange minimum, max 8 open trades, and then places the stop and target
- $3 margin, 10x, max 8 open trades
- Chart timeframes stay 1m, 5m, 15m, 1h, 2h, and 4h
