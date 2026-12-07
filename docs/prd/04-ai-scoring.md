# PRD Step 4 — AI BUY/SELL scoring + hard gates

**Status:** implemented on branch `cursor/futures-ai-step4-scoring-a013`  
**Depends on:** Step 3 market structure  
**Deploy:** none

## Ships

- Deterministic structure-first scorer (0–100) — **no LLM in order path**
- Hard decision gates: MTF agree, clear bias, side enabled, score ≥ 80, freshness, optional volume spike
- Soft confirms (volume / RSI / EMA) add points; volume only hard if `require_volume_spike`
- Tiers: `reject` / `eligible` (80–84) / `strong` (≥85)
- Reject taxonomy: `tf_not_aligned`, `no_clear_structure`, `side_disabled`, `score_below_floor`, `signal_stale`, `volume_ratio_below`

## Acceptance

- [x] Aligned bullish fixture clears score floor → BUY
- [x] TF conflict hard-rejects
- [x] Score floor / side disabled / stale / required volume tested
- [x] Decision payload has no LLM markers
- [x] No droplet deploy

## Next (needs go-ahead)

**Step 5** — Risk & capital protection (Cross-aware sizer, DD pauses, kill switch wiring)
