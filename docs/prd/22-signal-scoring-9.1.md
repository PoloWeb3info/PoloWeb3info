# PRD §9.1 — Signal Scoring

Weighted 100-point score used as an engineering filter after the centralized Signal Generation Engine (§9).

## Weights (initial)

| Condition | Weight |
|-----------|--------|
| 1h Trend | 15 |
| 15m Trend | 15 |
| Regression Trend | 15 |
| Regression Channel Setup | 10 |
| EMA Confirmation | 10 |
| RSI Confirmation | 10 |
| Volume Confirmation | 10 |
| Market Structure | 5 |
| Liquidity and Spread | 5 |
| Risk/Reward | 5 |
| **Total** | **100** |

## Classification

| Band | Label |
|------|--------|
| 85–100 | Strong Candidate |
| 75–84 | Qualified Candidate |
| Below 75 | Reject |

## Hard rules

- These are **initial engineering parameters**, not proven probabilities of success.
- A score **must not independently authorize a trade**.
- `Reject` demotes BUY `allow_trade` to false; Strong/Qualified still require the full engine + controls + risk path.

## API

`GET /api/admin/signals/scoring`  
Live preview scoring is included in `GET /api/admin/signals/`.
