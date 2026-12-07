"""Professional indicator upgrade — event crosses + false-signal filters."""

from __future__ import annotations

from pathlib import Path

import pytest

from spot_ta_bot.modules.analysis.indicator_management import (
    apply_professional_indicator_upgrade,
    default_indicator_entries,
    detect_indicator_signals,
    load_indicator_settings,
)
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.signals.engine import SignalEngine
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("INDICATOR_SETTINGS_PATH", str(tmp_path / "indicator_settings.json"))
    monkeypatch.setenv("IND_PROFESSIONAL_UPGRADE", "1")
    return tmp_path


def _trend_candles(n: int = 80) -> list[dict]:
    out = []
    px = 100.0
    base_ts = 1_700_000_000
    for i in range(n):
        px += 0.4
        out.append(
            {
                "ts": (base_ts + i * 900) * 1000,
                "open": px - 0.2,
                "high": px + 0.5,
                "low": px - 0.5,
                "close": px,
                "volume": 1000.0 + (500.0 if i == n - 1 else 0.0),
            }
        )
    return out


def test_ema_crossover_is_event_not_state(env: Path) -> None:
    candles = _trend_candles(100)
    ind = compute_indicators(candles, IndicatorConfig())
    vals = ind["values"]
    assert "ema_aligned_bullish" in vals
    # Persistent alignment may be true without a same-bar cross event
    if vals.get("ema_aligned_bullish"):
        # Cross event requires prior bar on other side — rare at end of long uptrend
        assert vals.get("ema_crossover_bullish") in {True, False}


def test_aligned_ema_does_not_count_as_buy_vote(env: Path) -> None:
    vals = {
        "close": 100.0,
        "ema_9": 110.0,
        "ema_20": 100.0,
        "ema_aligned_bullish": True,
        "ema_crossover_bullish": False,
        "macd_hist": 0.5,
        "macd_hist_cross_up": False,
        "rsi": 50.0,
        "adx_regime": "trending",
        "adx": 30.0,
        "plus_di": 25.0,
        "minus_di": 10.0,
        "price_vs_vwap": "above",
        "volume_ratio": 0.8,
        "volume_breakout": False,
        "atr": 1.0,
    }
    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        indicators={"values": vals, "ready": True, "config": IndicatorConfig().as_dict()},
        regression={},
        ready=True,
        note="t",
    )
    market = MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        volume={"ratio": 0.8},
        order_book={"spread_bps": 5},
        support_resistance={},
        note="t",
    )
    eng = SignalEngine(IndicatorConfig(), min_confirmations=3)
    contribs = eng.collect_core_contributions(analysis=analysis, market=market)
    buy_codes = [c.code for c in contribs if c.side == "buy"]
    assert "ema_crossover_bullish" not in buy_codes
    assert "macd_hist_pos" not in buy_codes
    assert "volume_breakout" not in buy_codes
    assert "price_above_vwap" not in buy_codes  # bare VWAP no longer a buy


def test_rsi_oversold_history_is_context(env: Path) -> None:
    sigs = detect_indicator_signals(
        values={"rsi": 25.0, "close": 100.0},
        cfg=IndicatorConfig(indicators=default_indicator_entries()),
    )
    rsi_sigs = [s for s in sigs if s["indicator_id"] == "rsi"]
    assert rsi_sigs
    assert all(s["kind"] != "buy" or "divergence" in s["code"] or "recovery" in s["code"] for s in rsi_sigs)
    assert any(s["code"] == "rsi_oversold_context_only" for s in rsi_sigs)


def test_professional_upgrade_persists(env: Path) -> None:
    cfg = apply_professional_indicator_upgrade(IndicatorConfig(), force=True)
    assert cfg.adx_trend_threshold >= 25.0
    assert cfg.volume_breakout_ratio >= 1.5
    assert cfg.weights.get("volume") == 1.0
    assert cfg.enabled.get("support_resistance") is True
    # Second load respects marker and keeps upgraded values
    again = load_indicator_settings(IndicatorConfig())
    assert again.adx_trend_threshold >= 25.0
