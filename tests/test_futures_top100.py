"""USDT-M futures Top-100 config + side decision + spot live block."""

from __future__ import annotations

from spot_ta_bot.modules.futures.config import FuturesConfig, load_futures_config, market_type_is_futures
from spot_ta_bot.modules.futures.engine import decide_side


def test_market_type_defaults_to_futures(monkeypatch) -> None:
    monkeypatch.delenv("MARKET_TYPE", raising=False)
    monkeypatch.delenv("TRADE_MARKET", raising=False)
    assert market_type_is_futures() is True


def test_load_futures_config_low_leverage(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("FUTURES_LEVERAGE", "2")
    monkeypatch.setenv("FUTURES_MAX_LEVERAGE", "3")
    monkeypatch.setenv("FUTURES_UNIVERSE_SIZE", "100")
    monkeypatch.setenv("FUTURES_MIN_QUOTE_VOLUME_24H", "1000000")
    cfg = load_futures_config()
    assert cfg.default_leverage == 2
    assert cfg.max_leverage == 3
    assert cfg.universe_size == 100
    assert cfg.min_quote_volume_24h == 1_000_000
    assert cfg.block_spot_live_orders is True


def test_decide_side_requires_dual_tf_agree() -> None:
    cfg = FuturesConfig(allow_long=True, allow_short=True)
    assert decide_side(direction_bias="bullish", confirmation_bias="bullish", cfg=cfg) == "BUY"
    assert decide_side(direction_bias="bearish", confirmation_bias="bearish", cfg=cfg) == "SELL"
    assert decide_side(direction_bias="bullish", confirmation_bias="bearish", cfg=cfg) is None
    assert decide_side(direction_bias="neutral", confirmation_bias="bullish", cfg=cfg) is None


def test_spot_submit_blocked_in_futures_mode(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    from spot_ta_bot.modules.execution.engine import ExecutionEngine

    eng = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
    # Force live path checks without exchange — futures gate runs first.
    monkeypatch.setattr(eng, "_live_enabled", lambda: True)
    out = eng.submit_pending_entry(symbol="BTC/USDT", qty=0.001, limit_price=100000.0)
    assert out.get("ok") is False
    assert out.get("reason") == "spot_live_disabled_futures_mode"
