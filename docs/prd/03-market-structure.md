# PRD Step 3 — Market Structure engine

**Status:** implemented on branch `cursor/futures-ai-step3-structure-a013`  
**Depends on:** Step 2 universe/market data  
**Deploy:** none

## Ships

- Confirmed N-bar pivots (no look-ahead / no repaint after confirmation)
- HH / HL / LH / LL labeling
- Structure character: bullish / bearish / chop / unknown
- BOS (continuation) and CHoCH (first counter-structure break)
- Invalidation level from last HL (bull) or LH (bear)
- Default **close-based** breaks; optional `wick` mode
- MTF summary (direction + confirmation agreement / `tf_not_aligned`)
- Diagnostic `StructureSnapshot.as_dict()` dump

## Acceptance

- [x] Golden fixtures for bullish BOS and bearish CHoCH
- [x] Wick-through alone is not a break in close mode
- [x] Pivot confirmation requires right-side bars
- [x] MTF aligned vs conflict reasons
- [x] Full suite green (no deploy)

## Next (needs go-ahead)

**Step 4** — AI BUY/SELL scoring + hard gates (score ≥ 80)
