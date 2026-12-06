# PRD §11 Step 4 — Position Sizing

After Risk Validation (§11 Step 3), calculate **quantity** from the **maximum permitted risk**.

## Risk calculation must include

| Input | Role |
|-------|------|
| Entry price | Planned buy level (adverse fill after slippage) |
| Estimated exit price | Planned take-profit / reward exit |
| Stop-loss price | Adverse exit level for max loss |
| Entry commission | Fee on open |
| Exit commission | Fee on close (stop path and target path) |
| Slippage allowance | One-way bps applied on entry and exit fills |

## Hard rule

**Do not calculate risk using stop-loss percentage alone.**

Quantity = `risk_budget / risk_per_unit`, where `risk_per_unit` is the full economic loss per base unit if stopped (fill prices ± commissions ± slippage). A naive `risk_budget / stop_loss_pct` size is retained only for comparison and is never the live quantity.

## Rules

- Hard rule: `not_stop_loss_pct_alone`
- Does not place an order (`places_order=false`)
- Failed / zero sizing demotes BUY → hold
- Strategy Engine will not emit BUY intent without `position_sizing.ok`

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/position-sizing` | Live / latest sizing result |

## Workflow stage

`position_sizing` (after `risk_validation`, before `signal_confirmation`)
