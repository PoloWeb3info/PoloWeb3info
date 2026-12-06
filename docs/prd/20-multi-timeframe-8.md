# PRD §8 — Multi-Timeframe Analysis

The bot analyzes multiple timeframes together with synchronized closed candles.

## Recommended roles

| Timeframe | Purpose |
|-----------|---------|
| 1h | Main market direction |
| 15m | Trend confirmation |
| 5m | Main entry analysis |
| 1m | Optional execution timing |

## Synchronization

All timeframe series share `sync_ts_ms = min(last_closed_end)` across required TFs. Forming candles are excluded. A completed 5m candle is never paired with an incomplete 1h candle treated as final.

## Confluence BUY example

1h Bullish · 15m Bullish · 5m Pullback · RSI bullish recovery · EMA bullish alignment · Regression lower channel reclaim · Volume confirmation → Strategy Engine BUY candidate.

## HTF veto

If the 1h trend is strongly bearish, a lower-timeframe bullish signal is rejected (`htf_strong_bearish_blocks_buy`) or score-scaled (`htf_conflict_score_scale`).

## API

`GET /api/admin/multi-timeframe/`
`GET|POST /api/admin/multi-timeframe/settings`
