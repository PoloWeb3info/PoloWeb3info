# PRD §11 Step 8 — Trade Completion

When the position **closes**:

1. Record actual exit fills  
2. Calculate gross PnL  
3. Subtract all commissions  
4. Subtract estimated or measured execution costs  
5. Calculate realized net PnL  
6. Update performance analytics  
7. Store the complete strategy snapshot  

## Hard rule

`close_records_realized_net_not_gross_alone`

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/trade-completion` | Live / latest completion |
| `GET /api/admin/trade-placement/trade-completions` | Completion history |

## Workflow stage

`trade_completion` (after `trade_monitoring`, before `pnl_calculation`)
