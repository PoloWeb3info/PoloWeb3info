"""Futures live must not require spot LIVE_TRADING_ENABLED (catch-22 fix)."""

from __future__ import annotations

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.execution.engine import Portfolio
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import TradeSignal
from spot_ta_bot.modules.signals.mandatory_conditions import evaluate_mandatory_buy_conditions
from spot_ta_bot.security import live_execution_authorized


def test_live_execution_authorized_uses_futures_gate(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("FUTURES_ENABLED", "1")
    monkeypatch.setenv("FUTURES_LIVE_ENABLED", "1")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "1")
    monkeypatch.setenv("PRD2_ALLOW_LIVE_UNLOCK", "1")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("BINANCE_API_KEY", "k")
    monkeypatch.setenv("BINANCE_API_SECRET", "s")
    monkeypatch.setattr(
        "spot_ta_bot.modules.exchange_credentials.credentials_present",
        lambda: True,
    )
    ok, reason = live_execution_authorized()
    assert ok is True
    assert reason == "authorized"


def test_mandatory_execution_mode_ok_when_futures_armed(monkeypatch) -> None:
    monkeypatch.setenv("MARKET_TYPE", "futures")
    monkeypatch.setenv("FUTURES_ENABLED", "1")
    monkeypatch.setenv("FUTURES_LIVE_ENABLED", "1")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "1")
    monkeypatch.setenv("PRD2_ALLOW_LIVE_UNLOCK", "1")
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "false")
    monkeypatch.setenv("BINANCE_API_KEY", "k")
    monkeypatch.setenv("BINANCE_API_SECRET", "s")
    monkeypatch.setattr(
        "spot_ta_bot.modules.exchange_credentials.credentials_present",
        lambda: True,
    )
    monkeypatch.setattr(
        "spot_ta_bot.modules.signals.mandatory_conditions.security_state",
        lambda: type(
            "S",
            (),
            {
                "live_orders_allowed": False,
                "reason": "live_trading_flag_off",
                "live_trading_enabled_flag": False,
            },
        )(),
    )

    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={"ready": True, "values": {"rsi": 55, "ema_trend": "bullish", "volume_ratio": 1.2}},
        regression={
            "ready": True,
            "reason": "ok",
            "classification": "neutral",
            "channel_signals": {"buy_candidates": [], "active_codes": []},
        },
    )
    market = MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        order_book={"mid": 100.0, "spread_bps": 2.0, "depth_quote": 50_000, "liquidity_quote": 50_000},
        volume={"ratio": 1.2},
    )
    mtf = {
        "ready": True,
        "direction": {"bias": "bullish"},
        "confirmation": {"bias": "bullish"},
        "confluence": {},
        "config": {"direction_timeframe": "30m", "confirmation_timeframe": "15m"},
    }
    scored = {
        "score": 90.0,
        "action": "buy",
        "allow_trade": True,
        "factor_breakdown": [],
        "signal": TradeSignal(
            action="buy",
            symbol="BTC/USDT",
            confidence=0.9,
            reasons=("futures",),
            allow_trade=True,
            confirmations=3,
            required_confirmations=3,
        ),
    }

    out = evaluate_mandatory_buy_conditions(
        symbol="BTC/USDT",
        analysis=analysis,
        market=market,
        mtf=mtf,
        scored=scored,
        portfolio=Portfolio(quote_usdt=100.0, starting_capital_usdt=100.0, fills=[], pending_orders=[]),
        requested_mode="live",
    )
    failed = out.get("failed") or []
    assert "execution_mode_and_legal" not in failed, failed
    assert "primary_strategy_setup" not in failed, failed
    assert "regression_valid" not in failed, failed
    assert "higher_timeframe_confirmation" not in failed, failed
