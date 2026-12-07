"""USDT-M futures Top-100 config + side decision + spot live block."""

from __future__ import annotations

from spot_ta_bot.modules.futures.config import FuturesConfig, load_futures_config, market_type_is_futures
from spot_ta_bot.modules.futures.engine import decide_side, futures_live_gate, open_futures_position


def test_market_type_defaults_to_futures(monkeypatch) -> None:
    monkeypatch.delenv("MARKET_TYPE", raising=False)
    monkeypatch.delenv("TRADE_MARKET", raising=False)
    assert market_type_is_futures() is True


def test_load_futures_config_margin_times_leverage(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("FUTURES_LEVERAGE", "10")
    monkeypatch.setenv("FUTURES_MAX_LEVERAGE", "10")
    monkeypatch.setenv("FUTURES_MARGIN_PER_TRADE_USDT", "3")
    monkeypatch.delenv("FUTURES_MAX_POSITION_USDT", raising=False)
    monkeypatch.delenv("LIVE_MAX_POSITION_USDT", raising=False)
    monkeypatch.setenv("FUTURES_UNIVERSE_SIZE", "100")
    monkeypatch.setenv("FUTURES_MIN_QUOTE_VOLUME_24H", "1000000")
    monkeypatch.delenv("FUTURES_LIVE_ENABLED", raising=False)
    cfg = load_futures_config()
    assert cfg.default_leverage == 10
    assert cfg.max_leverage == 10
    assert cfg.margin_per_trade_usdt == 3.0
    assert cfg.max_position_usdt == 30.0  # $3 margin × 10x
    assert cfg.universe_size == 100
    assert cfg.min_quote_volume_24h == 1_000_000
    assert cfg.block_spot_live_orders is True
    assert cfg.futures_live_enabled is False


def test_futures_live_gate_independent_of_spot_flag(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("FUTURES_ENABLED", "1")
    monkeypatch.setenv("FUTURES_LIVE_ENABLED", "0")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    gate = futures_live_gate()
    assert gate["allowed"] is False
    assert gate["reason"] == "futures_live_disabled"

    monkeypatch.setenv("FUTURES_LIVE_ENABLED", "1")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "1")
    monkeypatch.setenv("PRD2_ALLOW_LIVE_UNLOCK", "1")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")  # must stay off for futures arm
    monkeypatch.setenv("BINANCE_API_KEY", "k")
    monkeypatch.setenv("BINANCE_API_SECRET", "s")
    gate2 = futures_live_gate()
    assert gate2["allowed"] is False
    assert gate2["reason"] == "spot_live_flag_still_on"

    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setattr(
        "spot_ta_bot.modules.exchange_credentials.credentials_present",
        lambda: True,
    )
    gate3 = futures_live_gate()
    assert gate3["allowed"] is True
    assert gate3["reason"] == "authorized"


def test_volume_spike_config_defaults_optional(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.delenv("FUTURES_REQUIRE_VOLUME_SPIKE", raising=False)
    cfg = load_futures_config()
    assert cfg.require_volume_spike is False


def test_open_futures_dry_when_unarmed(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("FUTURES_LIVE_ENABLED", "0")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setattr(
        "spot_ta_bot.modules.futures.engine.fetch_top100_usdtm_symbols",
        lambda cfg=None: [{"symbol": "BTCUSDT", "quote_volume_24h": 1e9}],
    )
    monkeypatch.setattr(
        "spot_ta_bot.modules.futures.client.futures_balance_usdt",
        lambda: 20.05,
    )
    monkeypatch.setattr(
        "spot_ta_bot.modules.futures.engine._filters_for_symbol",
        lambda symbol, info=None: {"step": 0.001, "min_qty": 0.001, "tick": 0.1, "min_notional": 5.0},
    )

    out = open_futures_position(
        symbol="BTCUSDT",
        direction_bias="bullish",
        confirmation_bias="bullish",
        signal_score=90,
        mark_price=25_000,  # qty steps cleanly at default $25 notional
        dry_run=False,
    )
    assert out.get("ok") is True
    assert out.get("dry_run") is True
    assert out.get("executed") is False
    assert out.get("reason") == "futures_live_disabled"
    assert out.get("plan", {}).get("symbol") == "BTCUSDT"
    assert out.get("plan", {}).get("available_futures_usdt") == 20.05


def test_decide_side_requires_dual_tf_agree() -> None:
    cfg = FuturesConfig(allow_long=True, allow_short=True)
    assert decide_side(direction_bias="bullish", confirmation_bias="bullish", cfg=cfg) == "BUY"
    assert decide_side(direction_bias="bearish", confirmation_bias="bearish", cfg=cfg) == "SELL"
    assert decide_side(direction_bias="bullish", confirmation_bias="bearish", cfg=cfg) is None
    assert decide_side(direction_bias="neutral", confirmation_bias="bullish", cfg=cfg) is None


def test_spot_live_removed(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    from spot_ta_bot.modules.execution.engine import ExecutionEngine

    eng = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
    monkeypatch.setattr(eng, "_live_enabled", lambda: True)
    out = eng.submit_pending_entry(symbol="BTC/USDT", qty=0.001, limit_price=100000.0)
    assert out.get("ok") is False
    assert out.get("reason") == "spot_live_removed_use_futures"


def test_futures_signal_volume_optional_rsi_hard() -> None:
    from spot_ta_bot.modules.futures.signals import evaluate_futures_signal

    # Low volume still OK when spike not required (default).
    soft = evaluate_futures_signal(
        direction={"bias": "bullish", "rsi": 55, "ema_trend": "bullish", "volume_ratio": 0.8},
        confirmation={"bias": "bullish", "rsi": 52, "ema_trend": "bullish", "volume_ratio": 0.8},
        signal_score=85,
        require_volume_spike=False,
    )
    assert soft["ok"] is True
    assert soft["side"] == "BUY"
    assert soft.get("soft_notes")

    # Hard volume filter when explicitly required.
    hard = evaluate_futures_signal(
        direction={"bias": "bullish", "rsi": 55, "ema_trend": "bullish", "volume_ratio": 0.8},
        confirmation={"bias": "bullish", "rsi": 52, "ema_trend": "bullish", "volume_ratio": 0.8},
        signal_score=85,
        require_volume_spike=True,
    )
    assert hard["ok"] is False

    bad_rsi = evaluate_futures_signal(
        direction={"bias": "bullish", "rsi": 82, "ema_trend": "bullish", "volume_ratio": 1.8},
        confirmation={"bias": "bullish", "rsi": 82, "ema_trend": "bullish", "volume_ratio": 1.8},
        signal_score=85,
    )
    assert bad_rsi["ok"] is False
    assert bad_rsi["reason"] == "futures_signal_filters"
