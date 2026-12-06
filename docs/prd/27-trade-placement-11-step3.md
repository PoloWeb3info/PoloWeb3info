# PRD §11 Step 3 — Risk Validation

After Signal Creation (§11 Step 2), the **Risk Engine** validates the trade.

If **any** required condition fails, **reject the trade**.

## Checklist

| Check | Purpose |
|-------|---------|
| Current equity | Account equity above minimum |
| Available USDT | Quote balance enough for a min position |
| Existing positions | Block new BUY when already in a position (sim default) |
| Maximum position size | Sized within equity fraction + available quote |
| Stop-loss distance | SL% within allowed band |
| Estimated entry fee | Fee estimate within fee budget |
| Estimated exit fee | Fee estimate within fee budget |
| Expected slippage | Assumed slippage within max bps |
| Maximum daily loss | Day PnL not past loss cap |
| Minimum expected net reward | TP − fees − slippage ≥ minimum net |

## Rules

- Hard rule: `reject_if_any_risk_condition_fails`
- Does not place an order (`places_order=false`)
- Failed validation demotes BUY → hold and clears `executable_buy_candidate`
- Strategy Engine will not emit BUY intent without a passed risk validation

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/risk-validation` | Live / latest risk checklist result |

## Workflow stage

`risk_validation` (after `signal_creation`, before `signal_confirmation`)
