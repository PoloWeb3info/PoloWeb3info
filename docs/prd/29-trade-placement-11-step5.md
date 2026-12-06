# PRD §11 Step 5 — Order Placement

After Position Sizing (§11 Step 4), plan and (when authorized) place the entry.

## Preferred execution

| Style | When |
|-------|------|
| Limit | Price and market conditions allow (spread/depth) |
| Post-only limit | Supported and suitable (buy at/below bid) |
| Marketable limit | Only if within the strategy's slippage limit |
| Market | Only if explicitly permitted by the strategy's slippage limit |

## Hard rules

- **Do not chase price.**
- If the entry is not filled within the configured timeout:
  1. Cancel the order
  2. Verify cancellation
  3. Reconcile partial fills
  4. Re-evaluate the signal
  5. **Never blindly resubmit**

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/trade-placement/order-placement` | Live / latest placement plan |

## Workflow stage

`order_placement` (after `position_sizing`, before `signal_confirmation`)
