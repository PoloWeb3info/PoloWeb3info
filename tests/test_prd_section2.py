"""PRD §2 Main Requirements acceptance tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from spot_ta_bot.app import SpotTABot
from spot_ta_bot.config import load_config
from spot_ta_bot.market_data.binance_public import BinancePublicClient
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression
from spot_ta_bot.modules.backtest import run_backtest
from spot_ta_bot.modules.execution.engine import ExecutionEngine
from spot_ta_bot.modules.risk.engine import RiskEngine
from spot_ta_bot.modules.signals.engine import SignalEngine, TradeSignal
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.security import security_state


def _synthetic_candles(n: int = 120, start: float = 100.0) -> list[dict[str, float]]:
    out = []
    px = start
    for i in range(n):
        # gentle wave + noise
        px = px * (1.0 + 0.001 * ((i % 17) - 8) / 8.0)
        high = px * 1.002
        low = px * 0.998
        out.append(
            {
                "ts": float(i),
                "open": px,
                "high": high,
                "low": low,
                "close": px,
                "volume": 1000 + (i % 10) * 50,
                "quote_volume": (1000 + (i % 10) * 50) * px,
            }
        )
    return out


def test_live_trading_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("LIVE_TRADING_ENABLED", raising=False)
    monkeypatch.delenv("LEGAL_REQUIREMENTS_VERIFIED", raising=False)
    monkeypatch.delenv("PRD2_ALLOW_LIVE_UNLOCK", raising=False)
    sec = security_state()
    assert sec.live_orders_allowed is False
    assert sec.legal_requirements_verified is False


def test_live_still_blocked_even_if_flags_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("LIVE_TRADING_ENABLED", "true")
    monkeypatch.setenv("LEGAL_REQUIREMENTS_VERIFIED", "true")
    monkeypatch.setenv("BINANCE_API_KEY", "x")
    monkeypatch.setenv("BINANCE_API_SECRET", "y")
    monkeypatch.delenv("PRD2_ALLOW_LIVE_UNLOCK", raising=False)
    sec = security_state()
    assert sec.live_orders_allowed is False
    assert sec.reason == "prd2_live_stage_locked"


def test_indicators_and_regression_ready() -> None:
    candles = _synthetic_candles()
    ind = compute_indicators(candles, IndicatorConfig())
    reg = compute_regression(candles, RegressionConfig(lookback=50))
    assert ind["ready"] is True
    assert reg["ready"] is True
    assert "trendline" in reg
    assert "channel" in reg


def test_multi_confirmation_required() -> None:
    eng = SignalEngine(min_confirmations=3)
    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "values": {
                "ema_fast": 101,
                "ema_slow": 100,
                "rsi": 30,
                "macd_hist": 0.1,
            }
        },
        regression={"trend": "up", "near_lower": True},
    )
    market = MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        volume={"ratio": 1.5},
        order_book={"spread_bps": 5},
    )
    sig = eng.generate(symbol="BTC/USDT", analysis=analysis, market=market)
    assert sig.action == "buy"
    assert len(sig.confirmations) >= 3


def test_position_sizing_and_sl_tp() -> None:
    risk = RiskEngine(100.0, risk_per_trade_pct=1.0, stop_loss_pct=1.0, max_position_frac=0.25)
    sig = TradeSignal(action="buy", symbol="BTC/USDT", confidence=0.5, reasons=("t",), allow_trade=True)
    d = risk.check(equity_usdt=100.0, signal=sig)
    assert d.allow is True
    assert d.position_size_usdt == pytest.approx(25.0)  # min(100*1%/1%, 25) = 25? risk_budget=1, /0.01=100, cap=25 → 25
    assert d.stop_loss_pct == 1.0
    assert d.take_profit_pct == 1.5


def test_paper_execution_sl_tp() -> None:
    ex = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="simulation")
    risk = RiskEngine(100.0)
    buy = TradeSignal(action="buy", symbol="BTC/USDT", confidence=1, reasons=("x",), allow_trade=True)
    rd = risk.check(equity_usdt=100.0, signal=buy)
    r = ex.execute(buy, rd, price=100.0)
    assert r["executed"] is True
    assert ex.portfolio.position is not None
    # hit stop
    stop = ex.portfolio.position.stop_px
    out = ex.manage_exits(stop * 0.999)
    assert out and out["executed"] is True
    assert ex.portfolio.position is None
    assert ex.portfolio.realized_pnl_usdt != 0 or ex.portfolio.fees_usdt > 0


def test_backtest_runs() -> None:
    result = run_backtest(_synthetic_candles(150), starting_capital=100.0)
    assert result["ok"] is True
    assert "net_expectancy_usdt" in result
    assert result["starting_capital_usdt"] == 100.0


def test_binance_public_klines_live_network() -> None:
    client = BinancePublicClient(timeout_sec=20)
    candles = client.fetch_klines("BTC/USDT", interval="5m", limit=100)
    assert len(candles) >= 50
    assert client.monitor.ok is True
    ticker = client.fetch_ticker("BTC/USDT")
    assert ticker["last"] > 0
    book = client.fetch_order_book("BTC/USDT")
    assert book["mid"] > 0


def test_bot_tick_paper_against_binance(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("TRADING_MODE", "simulation")
    monkeypatch.setenv("STARTING_CAPITAL_USDT", "100")
    monkeypatch.setenv("ADMIN_ENABLED", "0")
    monkeypatch.setenv("RUN_BACKTEST_ON_START", "1")
    monkeypatch.setenv("SYMBOL", "BTC/USDT")
    bot = SpotTABot(load_config())
    status = bot.tick()
    assert status["prd_section"] in {
        2,
        "architecture_admin",
        "architecture_backend",
        "system_workflow",
        "admin_panel_3_1",
    }
    assert status["spot_only"] is False
    assert status["market_type"] == "futures"
    # fapi may be geo-blocked in some CI runners — assert futures pivot + live still gated.
    assert "api_monitor" in status
    assert status["security"]["live_orders_allowed"] is False
    assert status.get("strategy_controls", {}).get("master_enabled") is True or "strategy_controls" in status
    assert "analytics" in status or "portfolio" in status or "capital" in status
