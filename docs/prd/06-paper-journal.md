# PRD Step 6 — Paper execution + expectancy journal

**Status:** implemented on branch `cursor/futures-ai-step6-paper-a013`  
**Depends on:** Step 5 risk gates  
**Deploy:** none

## Ships

- `PaperBroker` market entry with fee model
- Mandatory simulated **algo** SL (`STOP_MARKET`) + TP (`TAKE_PROFIT_MARKET`) with `triggerPrice` (mirrors fapi algo semantics)
- `open_algo_orders()` listing (positions never book naked)
- Mark-price trigger closes; funding debit helper
- `TradeJournal` + fee-net **expectancy / profit factor / max DD** (by structure type)
- Optional JSONL append store

## Acceptance

- [x] E2E: structure → score → risk → paper open protected
- [x] SL/TP trigger closes into journal metrics
- [x] Naked open path impossible via public broker API
- [x] Honesty note on journal dump
- [x] No droplet deploy

## Next (needs go-ahead)

**Step 7** — Live adapter (code only; deploy still gated separately)
