# Volume Breakout Top 100 — Phase 1–2

Paper-first upgrade path. Binance Spot only. No profitability promise.

## Defaults

| Setting | Value |
|---|---|
| Universe | Top **100** USDT by 24h quote volume |
| Primary strategy | **Volume Breakout + Retest** (`strategy_c_…`) |
| Position size | **$50 USDT** max |
| Concurrent opens (VBR paper path) | **max 2** |
| Live multi-pair book (general) | **max 6** via `MAX_SIMULTANEOUS_POSITIONS` |
| Strong signal | **85+** preferred |
| Mode | **Paper first** until Phase 4 gates + user unlock |

## Activate

Admin (authenticated):

- `GET /api/admin/volume-breakout-top100/`
- `POST /api/admin/volume-breakout-top100/activate`

Or call `apply_upgrade_path_defaults(activate=True)` in process.

Env (compose): `VBR_PAPER_FIRST`, `VBR_UNIVERSE_SIZE`, `VBR_MAX_POSITIONS`, `VBR_MAX_POSITION_USDT`, `VBR_STRONG_SIGNAL_MIN`.

## Live gate

This path does **not** auto-enable live. Existing live deploy stays separate. Evaluate expectancy / profit factor / drawdown after fees — never wallet deposits alone.
