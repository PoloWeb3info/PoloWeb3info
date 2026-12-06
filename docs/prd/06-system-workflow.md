# System Workflow

```
Binance Market Data
→ Market Scanner
→ Candle Processing
→ Technical Indicator Calculation
→ Regression Trend Analysis
→ Market Structure Detection
→ Signal Generation
→ Signal Confirmation
→ Fee and Risk Calculation
→ Risk Approval
→ Paper Trading / Authorized Execution
→ Trade Monitoring
→ PnL Calculation
→ Admin Dashboard
```

## Hard rule

**The Strategy Engine must never send an order directly to Binance.**  
Every order request must pass through:

1. **Risk Management Engine** (approval)
2. **Order Management Engine** (placement)

Strategy may only emit an **order intent**. Execution is rejected unless a valid `RiskApproval` is attached.
