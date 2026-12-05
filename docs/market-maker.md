# Fee-aware market maker

Default strategy (`STRATEGY=market_maker`) for live Spot trading.

## Goal

Place **dense post-only (LIMIT_MAKER) quotes** so completed round-trips can clear Binance maker fees, instead of rare wide grid fills.

## Smart grid mode (`STRATEGY=smart_grid`) — recommended

Research-aligned **fee-aware spot grid** (Gate/Bitget/Freya guides):

- Grid **step ≥ 3× round-trip fees** (default ≥60 bps) so fills can clear costs
- **Fine-tick liquid pairs only** (rejects BANK-like 100 bps/tick death spirals)
- Few levels (default 6), **post-only** maker ladder — not IOC noise scalp
- Optional `AUTO_HOT_PAIR` switch when flat (still tick/liquidity filtered)
- Range stop if price collapses through the grid

Honest: grids profit in ranges; trends/fees can still lose. Not 100% win-rate.

## Momentum scalp mode (`STRATEGY=momentum`)

Directional **IOC market buy/sell** (not resting MM).

Research note: ms-scale cross-exchange lead-lag is **not** tradeable on public API (~100–400ms RTT). We use **multi-venue consensus** instead (Hedonist / cross-venue practice): Bybit + MEXC + OKX + Coinbase must agree (≥2 votes) before entry.

| Signal | Action |
|--------|--------|
| ≥3-venue pump (or score≥buy + ≥2 votes) | Fast IOC **buy** ~65% free quote |
| Thin-book IOC | ask/bid ± `MOM_IOC_SLIP_BPS` + one top-up if partial |
| After buy | **min-hold** (~45s) — no soft whipsaw sell |
| Real dump / red bag | IOC **sell**; green bag holds soft votes |
| +28 bps TP / −40 bps SL | IOC exit |
| After dump cooloff | bounce **buy** if venues recover |

**No grid bounds** — follows live mid only. Hold on up; sell on multi-venue down.

Spot cannot short — “profit on down” = sell on down signal, then rebuy lower/bounce.  
**Honest:** risk cannot be 0% and profit cannot be 100% — fees + adverse moves remain.

Env: `STRATEGY=momentum`, `MIN_VENUE_AGREE=2`, `MOM_BUY_SCORE`, `MOM_MIN_HOLD_SEC`, `MOM_IOC_SLIP_BPS`.

### Auto hot-pair switch (`AUTO_HOT_PAIR=1`)

Scans Binance **USDT spot** for pairs where **5m / 10m / 15m quote volume** is surging vs the prior window (public tickers + klines). Ranks hot names, prefers volume↑ with price not dumping, and **auto-switches** the momentum bot when flat.

Safety: leverage/UP-DOWN/stable denylist, min 24h quote volume + trade count, switch cooloff, switch only when inventory &lt; min notional, long-only. Not a profit guarantee — thin alts still lose to fees/slippage.

Env: `AUTO_HOT_PAIR`, `HOT_SCAN_SEC`, `HOT_MIN_QUOTE_VOL_24H`, `HOT_MIN_VOL_RATIO_5M`, `HOT_DENYLIST`, `HOT_ALLOWLIST`.

## Safe alpha + Bybit lead

| Mode | Behavior |
|------|----------|
| **Bybit lead** | Public Bybit XPL mid each cycle. Bybit pump / higher basis → chase **buy** on Binance; Bybit dump → chase **sell** on Binance (still post-only, no taker by default) |
| **Mark-out gate** | If recent fills show adverse mark-out, pause that side |
| **Vol brake** | High EWMA σ → cancel quotes / stand down |
| **Time hold** | Inventory held too long without edge → fee-aware soft exit |
| **Quote-skip** | Extremely toxic one-sided tape → skip fresh entries |

Env: `BYBIT_LEAD=1`, `MM_SAFE_ALPHA=1`, `BYBIT_LEAD_BPS`, `BYBIT_RET_BPS`, `MM_VOL_BRAKE_SIGMA`, `MM_MAX_HOLD_SEC`.

Honest limit: retail poll (~3–5s) is not HFT latency arb — Bybit is a **signal**, not guaranteed instant arb.

## Quote logic (trend-aware Avellaneda–Stoikov)

Dual-EMA + book imbalance → regime **bull / bear / range**:

| Regime | Behavior |
|--------|----------|
| **BULL** | Join/improve touch on bids (so fills happen in uptrends); target inv ~78%; asks trail high for more uptrend profit; chase requotes if bids lag mid |
| **BEAR** | Lose-safe: suppress buys, exit inventory near touch; stop-dump if mid ≪ avg_cost; target inv ~12% |
| **RANGE** | Classic fee-floor AS + cost-basis asks (`avg_cost×(1+2×fee+edge)`) |

Also: microprice fair value, adaptive edge, EWMA vol widen, post-only, ~95–97% free-quote deploy in bull while building inventory.

## Strong stop-loss (lose kom — no panic sell)

| Layer | Trigger | Action |
|-------|---------|--------|
| Soft inventory stop | mid ≤ avg_cost − **20 bps** | **No buys**; asks stay ≥ cost+2×fee (wait breakeven) |
| Hard inventory stop | mid ≤ avg_cost − **55 bps** | Crash flatten at touch only |
| Max daily loss | equity drop ≥ **$5** from day start | Halt + cancel |
| Peak trail | equity drop ≥ **$4** from session peak | Halt + cancel |
| Kill switch | panel / env | Immediate halt |

**Bug fixed:** old soft −8bps dump sold below cost → locked losses + fees. Soft stop now never sells under fee-aware breakeven.

**Why old bids never filled:** fee-floor parked ~50bps under mid; bullish tape never revisited those prices. Bull mode fixes that by chasing the touch.

See also [depth-tape-mm.md](depth-tape-mm.md) — multi-level depth + public trade-flow (CVD) design.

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
