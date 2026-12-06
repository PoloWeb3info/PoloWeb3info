# PRD §11 — How the Bot Should Place a Trade (Step 1)

Critical rule: the bot **must not** place a BUY immediately when RSI crosses 30 or when a single indicator changes direction. It must follow the complete signal-to-execution workflow.

## Step 1 — Market Detection

Scanner / MTF / analysis detect a **possible** trading opportunity. This stage **never places an order**.

### Example checklist (BTCUSDT-style)

- Positive 1h trend
- Positive 15m trend
- 5m pullback
- Regression lower channel reclaim
- RSI recovery (not raw oversold alone)
- Volume confirmation

### Enforcement

- `rsi_oversold` is **context only** (neutral) — not a BUY vote
- MTF confluence boosts score only — does not set `allow_trade`
- Strategy requires §11 opportunity and/or §10 strategy winner before execute
- Workflow stage: `market_detection` (after MTF, before signal generation)

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/` | §11 overview + steps |
| `GET /api/admin/trade-placement/market-detection` | Live Step 1 evaluate |
| `GET /api/admin/trade-placement/detections` | Detection history |

## Next

Awaiting PRD subsections for Steps 2+ (signal assembly → gates → risk → execution).
