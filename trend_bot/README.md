# Trend Bot

Simple Binance USDT-M bot.

- Live analysis is the closed aligned 4h inside-bar breakout, both sides
- The second candle sits strictly inside the mother. The third opens on the unbroken side and closes 0.05% to 0.25% through the mother edge
- Prior 1,440 closed minutes need at least 20M quote volume at confirmation and again at entry
- Entry waits at least 60 seconds and less than 30 minutes, and only inside the zone
- Stop is fixed 0.95% behind the mother edge. Target is 4R from the fill
- Size stays at or under $30. At most 2 plans are issued per Dhaka day
- An unissued, expired, or startup-skipped candidate is not shown as a trade signal
- $3 margin, 10x, max 8 open trades
- Chart viewing timeframes stay 1m, 5m, 15m, 1h, and 4h. The trade read is 4h
