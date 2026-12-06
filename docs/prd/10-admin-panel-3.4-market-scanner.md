# Admin Panel — §3.4 Market Scanner

Automatic continuous scanner for selected Binance Spot USDT pairs.

## Default watchlist

BTCUSDT · ETHUSDT · SOLUSDT · BNBUSDT · XRPUSDT

Admin can add/remove symbols (USDT quote only).

## Filters

24h Quote Volume · Price Change · Spread · Trading Volume · Volatility · ATR · Order Book Depth · Minimum Liquidity · Maximum Spread · Market Status

## Display columns

Symbol · Current Price · 24h Change · 24h Volume · Bid · Ask · Spread % · Market Trend · RSI · EMA Trend · Regression Trend · Signal Score · Strategy Status (+ Tradable / Market Status)

## Tradability

Never assumed. Loaded dynamically from Binance `exchangeInfo` (status, spot trading allowed, quote asset, LOT_SIZE / PRICE_FILTER / MIN_NOTIONAL).
