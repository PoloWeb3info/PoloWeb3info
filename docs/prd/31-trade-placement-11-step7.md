# PRD §11 Step 7 — Protection and Exit

Once a position is **filled**:

1. Calculate the actual average entry  
2. Recalculate stop-loss and take-profit using actual fills  
3. Place supported protective exit orders  
4. Verify that protection is active  
5. Monitor the position continuously  

## If protection placement fails

1. Stop opening new positions  
2. Trigger a critical alert  
3. Reconcile exchange order state  
4. Apply the configured emergency exit procedure  

## Hard rule

`protection_required_after_fill;fail_stops_new_entries`

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/protection-and-exit` | Live / latest protection status |

## Workflow stage

`protection_and_exit` (after `fill_confirmation`, before `trade_monitoring`)
