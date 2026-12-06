# PRD §6 — Technical Indicator Engine

All indicators are calculated automatically. Admin has a dedicated **Indicator Management** page.

## Admin capabilities

- Enable / disable each indicator
- Change parameters
- Select timeframe
- Change source (`close` / `open` / `hl2` / `hlc3` / `ohlc4`)
- Configure signal conditions
- Configure indicator weight
- See current values
- View historical signals
- Compare indicator performance

## Catalog

EMA Cross · RSI · MACD · Bollinger Bands · ATR · Volume MA

## Persistence

- Settings: `indicator_settings.json` (hot-applied)
- History: `indicator_history.json` (confirmed closed-candle signals)

## API

- `GET /api/admin/indicators/` — management payload + live values
- `POST /api/admin/indicators/settings` — save + hot-apply
- `GET /api/admin/indicators/history` — historical signals
- `GET /api/admin/indicators/compare` — performance comparison
