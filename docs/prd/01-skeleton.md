# PRD Step 1 — Futures AI skeleton (paper-only)

**Status:** implemented on branch `cursor/futures-ai-step1-skeleton-a013`  
**Roadmap:** Project store `docs/futures-ai-trading-roadmap.md`  
**Deploy:** none (droplet remains torn down)

## Ships

- New package `futures_ai_bot/` (Futures-first; not a Spot retrofit)
- Locked defaults: Binance USDT-M, Top 100 size, Cross, long+short, $3×10x, score ≥ 80
- Paper/simulation default; live blocked unless fully armed
- Security stubs: kill switch, spot-order block, no withdraw
- Sizing helper: margin × leverage → notional cap
- Placeholder modules for Steps 2–7
- Unit tests for config / sizing / arming
- README honesty clause

## Acceptance

- [x] `MARKET_TYPE=spot` rejected
- [x] Default mode paper; live not armed
- [x] Sizing `$3 × 10 = $30` notional
- [x] `min_signal_score` cannot load below 80
- [x] Kill switch blocks orders
- [x] No droplet deploy in this step

## Next (needs go-ahead)

**Step 2** — Market data adapter + strict Top 100 universe
