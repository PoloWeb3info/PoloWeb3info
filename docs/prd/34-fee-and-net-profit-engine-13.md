# PRD §13 — Fee and Net Profit Engine

Calculate profitability **before every proposed entry**.

## Required data

- Actual account commission rate  
- Maker/Taker classification  
- Applicable discounts  
- Entry fee  
- Exit fee  
- Spread  
- Slippage  
- Commission asset conversion  

## Formula

```
Net PnL = Gross PnL - Entry Fee - Exit Fee - Other Execution Costs
```

Expected net profit uses realistic fill assumptions (adverse slip + half-spread).

## Initial rule

**Expected Net Profit ≥ 3 × estimated total transaction cost.**

Do not execute a trade just because the price movement is positive.  
Reject trades with insufficient expected net profitability.

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/fee-net-profit/` | Overview + required data + config |
| `GET /api/admin/fee-net-profit/evaluate` | Live / latest evaluation |

## Workflow

Enhances stage `fee_and_risk_calculation` and gates `risk_approval` on `allow_entry`.
