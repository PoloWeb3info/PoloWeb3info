# AI Futures Pro (greenfield)

Paper-first Binance USDT-M Futures system: selective 5–10 scanner, deep candle multi-confirm analysis, futures-intel hooks, multi-entry/TP risk engine, admin dashboard.

**No** imports from legacy `futures_ai_bot`. **No** profitability promise. Live trading stays off until Phase 8 separate approval (`BOT_TRADING_ENABLED=false`, `BOT_PAPER_MODE=true`).

## Quick start

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env   # set BOT_ADMIN_PASSWORD
python -m ai_futures_pro.dashboard.app
```

Open `http://127.0.0.1:8080/`.

## Layout

- `ai_futures_pro/market_data` — Binance public REST
- `ai_futures_pro/analysis` — deep candle + structure + multi-confirm
- `ai_futures_pro/scanner` — selective 5–10 ranking
- `ai_futures_pro/engine` — paper broker + scaled entry/TP plans
- `ai_futures_pro/dashboard` — Phase 7–8 Control · Auth · Analysis · Live · Strategies · Risk · History
- `ai_futures_pro/security` — Step 8.1 Admin Authentication (Argon2id · 2FA · rate limit)
- `ai_futures_pro/strategy` — Step 7.4 strategy enable/disable + backtest slots
- `ai_futures_pro/risk/control_center.py` — Step 7.5 Risk + Emergency Control Center
- `ai_futures_pro/performance` — Step 7.6 Trade History & Performance metrics
