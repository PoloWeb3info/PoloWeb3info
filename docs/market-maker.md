# Fee-aware market maker

Default strategy (`STRATEGY=market_maker`) for live Spot trading.

## Goal

Place **dense post-only (LIMIT_MAKER) quotes** so completed round-trips can clear Binance maker fees, instead of rare wide grid fills.

## Quote logic (advanced practical Avellaneda–Stoikov)

1. **Fair value** = microprice(mid, book imbalance) — lean against adverse flow.
2. **Target inventory** ≈ `MM_TARGET_INV_FRAC` × max inventory (default **45%**) so both sides can work.
3. **Reservation** = fair − skew(inventory − target). Below target → aggressive bids; above → aggressive asks.
4. **Half-spread floor** = `maker_fee + adaptive_edge` (tightens when starved of fills, widens under inventory stress).
5. **Cost-basis ask floor**: when holding inventory, asks ≥ `avg_cost × (1 + 2×fee + edge)` so completed round-trips clear fees.
6. Widen on **EWMA vol**; denser levels (`MM_QUOTE_LEVELS=3`, tighter spacing).
7. **Queue-preserving requotes** (higher threshold) — cancel/replace only when needed.
8. Post-only; sells sized to free base; buys capped by inventory room + ~95% free quote when below target.

**Reality check:** on 1-tick books, touch spread ≪ 2× maker fee. Profit is from oscillation through fee-floored levels + cost-basis exits — not from capturing the 1-tick touch alone.

## Safety (always on)

| Control | Role |
|---------|------|
| `MAX_POSITION` / `MM_MAX_INVENTORY` | Hard inventory cap |
| `MAX_DAILY_LOSS_USDT` | Halt + cancel on daily loss |
| `KILL_SWITCH` | Immediate halt |
| `MAX_OPEN_ORDERS` | Cap resting quotes |
| post-only | Never take; avoid fee upgrade / crossing |

Paper mode and volume-gen remain in code for offline tests only — **removed from the control-panel default UX**. Live Spot + API keys required.

## Typical XPL/~100 USDT knobs

- `ORDER_SIZE` / `MM_ORDER_SIZE` ≈ 45–50 USDT top level (~1800 XPL near 0.026); bot **scales buys to ~95% free USDT**
- `MM_QUOTE_LEVELS=3` for denser fills across the book
- `MAX_POSITION` ≈ 95% of book in base (~3600–3800 XPL)
- `MAX_DAILY_LOSS_USDT=10`, `KILL_SWITCH=false` until you need it
- `MM_MAKER_FEE=0.001`, `MM_MIN_EDGE=0.0003` (fee floor kept — profitability needs it)

Not a profit guarantee: adverse selection and one-sided fills still dominate if vol spikes. Caps are mandatory.
