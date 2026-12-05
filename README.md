# Binance Spot Trading Bot

Live-first Spot bot with a **fee-aware market maker** (Avellaneda–Stoikov style) as the default strategy, plus legacy grid. Control panel on `:8080`.

See [docs/market-maker.md](docs/market-maker.md) for quote math and safety.

## Features

- **Market maker**: inventory-skewed reservation price, half-spread floored at maker fee + edge, vol widen, post-only quotes
- Legacy arithmetic/geometric grid (`STRATEGY=grid`)
- Live Binance spot via [CCXT](https://github.com/ccxt/ccxt); paper simulator for offline tests only
- Risk controls: kill switch, max daily loss, max open orders, max inventory
- Status JSON + file/console logging
- Docker + docker-compose + web control panel

## Quick start (offline paper test)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# PAPER=true STRATEGY=grid for local smoke without keys
python -m binance_spot_grid --max-cycles 20
```

Status: `data/status.json`  
Logs: `data/bot.log`

## Customize

| Env / config | Meaning | Safe default |
|---|---|---|
| `STRATEGY` | `market_maker` \| `grid` | `market_maker` |
| `PAPER` | `true` = simulate, `false` = live | `false` (live-first) |
| `SYMBOL` | CCXT symbol | `XPL/USDT` |
| `ORDER_SIZE` / `MM_ORDER_SIZE` | Base amount per quote level | ~15–20 USDT notional |
| `MAX_POSITION` / `MM_MAX_INVENTORY` | Cap on base held | ~70% of book |
| `MM_MAKER_FEE` / `MM_MIN_EDGE` | Fee floor + edge (fraction) | `0.001` / `0.0003` |
| `GRID_LOWER` / `GRID_UPPER` | Grid range (grid mode) | pair-dependent |
| `MAX_OPEN_ORDERS` | Cap on resting orders | `8` |
| `MAX_DAILY_LOSS_USDT` | Halt if equity drops this much in a day | `10` |
| `KILL_SWITCH` | Immediate halt | `false` |
| `BINANCE_API_KEY` / `SECRET` | Required for live | empty |

Edit `config.yaml` or set env vars (env wins). Never enable withdrawals — this bot never calls withdraw APIs.

## Docker

```bash
cp .env.example .env
docker compose build
docker compose up -d          # paper by default
docker compose logs -f
docker compose down
```

## Live mode (danger)

1. Create a Binance API key with **spot trade only** (no withdraw).
2. Set `PAPER=false` and keys in `.env`.
3. Keep `ORDER_SIZE` and `MAX_POSITION` tiny for first runs.
4. Set `KILL_SWITCH=true` to force-stop.

## Tests

```bash
pip install -r requirements.txt
pytest -q
```

## Deploy on AI trading server

See project doc: deploy notes for `root@188.166.180.145`.

```bash
git clone <this-repo> /opt/binance-spot-grid
cd /opt/binance-spot-grid
cp .env.example .env
# edit .env / config.yaml for paper range around current BTC price
docker compose up -d --build
```

## Control panel

Web UI on port **8080** (service `control-panel`):

```bash
# set CONTROL_PANEL_PASSWORD in .env (default change-me)
docker compose up -d --build control-panel
# open http://HOST:8080
```

Open the host firewall for TCP 8080 (`ufw allow 8080/tcp`).  
The panel mounts the Docker socket to start/stop/recreate `grid-bot` — treat the panel password as sensitive.

**Alpha listed:** the pair finder can load Binance Alpha *program* tokens (live public token-list API, not the spot `ALPHA/USDT` ticker). Search/start those in **paper** by default; live Alpha-venue orders are not wired into this spot bot yet. See `control_panel/alpha_markets.py`.

**Order book:** right-side live depth (spot `depth` / Alpha `fullDepth`).

**Volume generator:** opt-in fee-only round-trip — when spread ≤ 0.001% and the same size is on best bid **and** ask, buy+sell near-instantly against the book (rate-limited; residual: partial fills / latency). Paper-first; ToS risk note in the panel. See `binance_spot_grid/volume_gen.py`.

**Trade history:** last trade + full ledger (`data/trades.json`); fees/volume panel. With API keys: real free balances + Binance `myTrades` (API tab). Paper vs live labels stay explicit.

## Layout

```
binance_spot_grid/   # Python package
control_panel/       # FastAPI web control panel
config.yaml          # defaults
.env.example
Dockerfile
docker-compose.yml
tests/
data/                # status + logs (gitignored)
```
