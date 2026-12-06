# PRD §12 — Stop-Loss and Take-Profit Engine

The Bot must support:

| Stop-loss | Take-profit |
|-----------|-------------|
| Fixed Percentage | Fixed Risk/Reward Target |
| ATR-based | Partial Take-profit |
| Swing Low-based | Trailing Stop |
| Regression Structure-based | Break-even Stop |

## Initial paper-trading limits

| Limit | Value |
|-------|-------|
| Risk per trade | 0.25% of total equity |
| Maximum daily loss | 1% of initial daily equity |
| Maximum weekly loss | 2.5% |
| Maximum drawdown threshold | 5% |
| Maximum simultaneous position | 1 |
| Maximum consecutive losses | 3 |

These are **initial paper-trading limits**. They must be validated before any live-mode consideration (`validated_for_live=false` by default).

## Protective orders

Use exchange-supported OCO (or sim OCO-linked pending SL+TP) where compatible. Spot-only: may sell inventory, **never** open a short.

## API

| Path | Purpose |
|------|---------|
| `GET /api/admin/stop-take/` | Overview + supported modes + paper limits |
| `GET /api/admin/stop-take/plan` | Live / computed SL/TP plan |
| `GET /api/admin/stop-take/paper-limits` | Paper risk gate evaluation |

## Workflow stage

`stop_take_engine` (after `protection_and_exit`, before `trade_monitoring`)
