# Binance Spot Grid Bot

Production-ready-ish **Binance Spot GRID** bot for `BTC/USDT` (configurable).  
Defaults to **paper mode** — no API keys required.

## Features

- Arithmetic or geometric grid levels
- Paper simulator (default) and live Binance spot via [CCXT](https://github.com/ccxt/ccxt)
- Risk controls: kill switch, max daily loss, max open orders, max position
- Status JSON + file/console logging
- Docker + docker-compose deploy

## Quick start (paper)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m binance_spot_grid --max-cycles 20
# or one shot:
python -m binance_spot_grid --once
```

Status: `data/status.json`  
Logs: `data/bot.log`

## Customize

| Env / config | Meaning | Safe default |
|---|---|---|
| `PAPER` | `true` = simulate, `false` = live | `true` |
| `SYMBOL` | CCXT symbol | `BTC/USDT` |
| `GRID_LOWER` / `GRID_UPPER` | Price range | 90k–110k |
| `GRID_LEVELS` | Inclusive levels | `10` |
| `ORDER_SIZE` | Base amount per level | `0.0001` BTC |
| `MAX_POSITION` | Cap on base held | `0.001` |
| `MAX_OPEN_ORDERS` | Cap on resting orders | `20` |
| `MAX_DAILY_LOSS_USDT` | Halt if equity drops this much in a day | `25` |
| `KILL_SWITCH` | Immediate halt | `false` |
| `BINANCE_API_KEY` / `SECRET` | Required only when `PAPER=false` | empty |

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
