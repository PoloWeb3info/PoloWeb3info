# PRD Step 5 — Risk & capital protection

**Status:** implemented on branch `cursor/futures-ai-step5-risk-a013`  
**Depends on:** Step 4 scoring  
**Deploy:** none

## Ships

- `AccountRiskState` for Cross book snapshot (equity, DD, daily/weekly PnL, positions)
- `evaluate_entry_risk` gates:
  - arming / kill switch
  - max concurrent positions
  - daily / weekly loss pauses
  - max drawdown pause
  - consecutive-loss cooldown
  - $3×10x sizing + leverage/notional caps
  - available margin + Cross over-commit check
  - liquidation distance buffer (when known)
- Quantity hint from mark price (pre exchange-filter)
- `apply_loss_streak` helper

## Acceptance

- [x] Default path allows entry with $3×10x plan
- [x] Caps cannot exceed configured leverage/notional
- [x] Pause triggers block new entries (tests)
- [x] Kill switch blocks
- [x] No droplet deploy

## Next (needs go-ahead)

**Step 6** — Paper execution + expectancy / PF / DD journal
