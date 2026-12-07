# PRD Step 2 — Market data + strict Top 100 universe

**Status:** implemented on branch `cursor/futures-ai-step2-universe-a013`  
**Depends on:** Step 1 skeleton  
**Deploy:** none

## Ships

- Public fapi client (`exchangeInfo`, `ticker/24hr`, `klines`) with injectable HTTP for tests
- Strict Top-100 USDT-M perpetual ranking by 24h quote volume
- Excludes stables/junk, non-TRADING, non-PERPETUAL, dated deliveries
- Hard gate: outside Top-N → `not_in_top100_universe` (**no soft bypass**)
- MTF kline helper for 30m direction + 15m confirmation (drops unclosed bar)

## Acceptance

- [x] Universe length ≤ configured N (≤ 100)
- [x] Stables / delivery / BREAK excluded
- [x] Volume floor applied
- [x] Outside Top-N rejected even if tradable
- [x] Fetch failure rejects (no soft allow)
- [x] Fixture tests (no live network required)

## Next (needs go-ahead)

**Step 3** — Market Structure engine (HH/HL/LH/LL, BOS, CHoCH)
