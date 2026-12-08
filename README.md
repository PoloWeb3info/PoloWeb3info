# Futures AI Bot (Binance USDT-M)

Professional **USDT-M Futures** trading bot rebuild — paper-first, structure + gated AI scoring.

## Honesty

**No profitability promise.** Evaluate fee-net **expectancy**, **profit factor**, and **drawdown** — not win rate alone. Wallet equity is not trading PnL when deposits/withdrawals occurred.

## Locked defaults (Step 1)

| Setting | Value |
|---|---|
| Market | Binance USDT-M Futures only |
| Universe | Top 100 (wired in Step 2) |
| Margin | Cross |
| Direction | Long + short |
| Size | ~$3 margin × 10x (~$30 notional) |
| Signal floor | Score ≥ 80 |
| Mode | Paper (live blocked until explicit unlock) |

## Status

- **Step 1:** package skeleton, locked config, sizing, security/arming stubs
- **Step 2:** public fapi client + **strict** Top 100 universe + MTF klines helper
- **Step 3:** market structure engine (HH/HL/LH/LL, BOS, CHoCH, MTF summary)
- **Step 4:** deterministic AI BUY/SELL scoring + hard gates (score ≥ 80)
- **Step 5:** Cross-aware risk gates (caps, DD/daily pauses, cooldown, kill switch)
- **Step 6:** paper broker + mandatory algo SL/TP sim + expectancy/PF/DD journal
- **Step 7:** live fapi adapter (HMAC + algo SL/TP + reconcile); **live default OFF**; **no deploy**
- **Step 8 (this branch):** realtime dashboard (signals, trades, SL/TP chart marks, Start/amount/Cross-Isolated/leverage, activity, WebSocket)
- Droplet `188.166.180.145` stays undeployed until a later **explicit** unlock

## Dashboard

```bash
export ADMIN_PASSWORD='your-same-env-password'
pip install -r requirements.txt
python -m futures_ai_bot.dashboard.app
# open http://127.0.0.1:8080
```

Password env order: `ADMIN_PASSWORD` → `CONTROL_PANEL_PASSWORD` → `DASHBOARD_PASSWORD` (same pattern as prior bots).

## Quick check

```bash
python -m futures_ai_bot.app
python -m pytest -q
```

## Roadmap

Project store: `docs/futures-ai-trading-roadmap.md` (user-facing plan). Repo PRD slice: `docs/prd/01-skeleton.md`.
