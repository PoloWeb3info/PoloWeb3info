# Fee-aware market maker

Default strategy (`STRATEGY=market_maker`) for live Spot trading.

## Goal

Place **dense post-only (LIMIT_MAKER) quotes** so completed round-trips can clear Binance maker fees, instead of rare wide grid fills.

## Quote logic (practical Avellaneda–Stoikov)

1. **Mid** from the Spot book.
2. **Reservation price** = mid − inventory skew  
   Skew grows with inventory fraction × γ × σ² (capped in bps). Long inventory → lower reservation → favor selling.
3. **Half-spread floor** = `maker_fee + min_edge` (default **10 + 3 = 13 bps** per side).  
   Without this floor, retail MM loses to fees on thin alts.
4. Widen further when **realized vol (EWMA)** rises or inventory is extreme.
5. **Levels**: `MM_QUOTE_LEVELS` (default 2) with spacing; outer sizes decay.
6. **Spot inventory**: sells sized to free base only (partial OK); buys blocked near `MM_MAX_INVENTORY` / `MAX_POSITION`.
7. **Requote** when best bid/ask drift past `requote_threshold_bps` or side count changes. Cancel-all then replace (post-only).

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
