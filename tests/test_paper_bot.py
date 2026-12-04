"""Paper-mode smoke tests (no API keys)."""

from __future__ import annotations

from binance_spot_grid.bot import GridBot
from binance_spot_grid.config import BotConfig, GridConfig, RiskConfig
from binance_spot_grid.exchange import PaperExchange
from binance_spot_grid.risk import RiskManager
from binance_spot_grid.status import read_status, write_status


def _cfg(tmp_path) -> BotConfig:
    return BotConfig(
        symbol="BTC/USDT",
        paper=True,
        poll_interval_sec=0.01,
        status_path=str(tmp_path / "status.json"),
        log_path=str(tmp_path / "bot.log"),
        paper_start_price=100_000.0,
        paper_base_balance=0.001,  # inventory so sells can place
        paper_quote_balance=1_000.0,
        grid=GridConfig(
            lower_price=90_000,
            upper_price=110_000,
            levels=5,
            order_size=0.0001,
        ),
        risk=RiskConfig(
            max_position=0.01,
            max_open_orders=20,
            max_daily_loss_usdt=500,
            kill_switch=False,
        ),
    )


def test_paper_bootstrap_places_orders(tmp_path):
    cfg = _cfg(tmp_path)
    ex = PaperExchange(
        start_price=100_000,
        base_balance=0.001,
        quote_balance=1_000,
        volatility=0.0,
    )
    bot = GridBot(cfg, exchange=ex)
    bot.bootstrap()
    open_orders = ex.fetch_open_orders(cfg.symbol)
    assert len(open_orders) >= 1
    assert any(o.side == "buy" for o in open_orders)


def test_paper_fill_places_pair(tmp_path):
    cfg = _cfg(tmp_path)
    ex = PaperExchange(
        start_price=100_000,
        base_balance=0.001,
        quote_balance=5_000,
        volatility=0.0,
    )
    bot = GridBot(cfg, exchange=ex)
    bot.bootstrap()
    # Force price down to fill a buy
    buys = [o for o in ex.fetch_open_orders(cfg.symbol) if o.side == "buy"]
    assert buys
    target = min(buys, key=lambda o: o.price)
    ex.set_price(target.price)
    fills = ex.poll_fills(cfg.symbol)
    assert fills
    for f in fills:
        bot._handle_fill(f)
    # Should have a sell above the filled buy level
    sells = [o for o in ex.fetch_open_orders(cfg.symbol) if o.side == "sell"]
    assert any(o.level_index == target.level_index + 1 for o in sells)


def test_kill_switch_blocks(tmp_path):
    cfg = _cfg(tmp_path)
    cfg.risk.kill_switch = True
    rm = RiskManager(cfg.risk)
    ok, reason = rm.check(
        equity_usdt=1000,
        base_position=0,
        open_orders=0,
    )
    assert not ok
    assert "kill_switch" in reason


def test_status_roundtrip(tmp_path):
    path = tmp_path / "status.json"
    write_status(path, {"mode": "paper", "price": 1.0})
    data = read_status(path)
    assert data is not None
    assert data["mode"] == "paper"
    assert "updated_at" in data


def test_run_once_writes_status(tmp_path):
    cfg = _cfg(tmp_path)
    bot = GridBot(cfg)
    bot._running = True
    bot.bootstrap()
    bot.run_once()
    status = read_status(cfg.status_path)
    assert status is not None
    assert status["mode"] == "paper"
    assert status["symbol"] == "BTC/USDT"
