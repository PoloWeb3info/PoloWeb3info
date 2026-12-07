"""PRD §6.1 — Required Indicators + optional modules + anti-redundancy."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.indicator_management import (
    default_indicator_entries,
    load_indicator_settings,
)
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.engine import SignalEngine


def _candles(n: int = 220, start: float = 100.0) -> list[dict[str, float]]:
    out = []
    for i in range(n):
        noise = ((i % 11) - 5) * 0.2
        c = start + 0.25 * i + noise
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": c - 0.08,
                "high": c + 0.55,
                "low": c - 0.55,
                "close": c,
                "volume": 12.0 + (i % 6) * 4,
            }
        )
    return out


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("INDICATOR_SETTINGS_PATH", str(tmp_path / "indicator_settings.json"))
    monkeypatch.setenv("INDICATOR_HISTORY_PATH", str(tmp_path / "indicator_history.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_required_defaults_and_values(env: Path) -> None:
    cfg = load_indicator_settings(IndicatorConfig())
    assert cfg.ema_fast == 9
    assert cfg.ema_slow == 20
    assert cfg.ema_50 == 50
    assert cfg.ema_200 == 200
    assert cfg.rsi_buy_below == 30.0
    assert cfg.rsi_sell_above == 70.0
    assert cfg.adx_period == 14
    assert cfg.adx_trend_threshold == 25.0
    assert cfg.is_enabled("ema") and cfg.is_enabled("rsi") and cfg.is_enabled("adx") and cfg.is_enabled("vwap")
    assert cfg.is_enabled("supertrend") is False
    assert cfg.is_enabled("stoch_rsi") is False
    assert cfg.is_enabled("obv") is False
    assert cfg.is_enabled("support_resistance") is True

    out = compute_indicators(_candles(220), cfg)
    assert out["ready"] is True
    assert out["section"] == "6.1_required_indicators"
    vals = out["values"]
    for k in ("ema_9", "ema_20", "ema_50", "ema_200", "rsi", "macd", "bb_mid", "atr", "adx", "vwap", "volume_ratio"):
        assert vals.get(k) is not None, k
    assert vals["ema_trend"] in {"bullish", "bearish", "mixed"}
    assert vals["adx_regime"] in {"trending", "sideways"}
    assert vals["price_vs_vwap"] in {"above", "below"}
    assert "anti_redundancy" in out
    assert set(out["anti_redundancy"]["trend_family"]) >= {"ema", "macd", "supertrend"}


def test_optional_modules_default_off_can_enable(env: Path) -> None:
    cfg = load_indicator_settings(IndicatorConfig())
    out = compute_indicators(_candles(220), cfg)
    assert out["optional_modules"]["supertrend"] is False
    assert out["values"]["supertrend"] is None

    cfg.enabled["supertrend"] = True
    cfg.indicators["supertrend"]["enabled"] = True
    cfg.enabled["stoch_rsi"] = True
    cfg.indicators["stoch_rsi"]["enabled"] = True
    cfg.enabled["obv"] = True
    cfg.indicators["obv"]["enabled"] = True
    cfg.enabled["pivots"] = True
    cfg.indicators["pivots"]["enabled"] = True
    cfg.enabled["support_resistance"] = True
    cfg.indicators["support_resistance"]["enabled"] = True
    out2 = compute_indicators(_candles(220), cfg)
    assert out2["values"]["supertrend"] is not None
    assert out2["values"]["supertrend_direction"] in (1, -1)
    assert out2["values"]["stoch_rsi_k"] is not None
    assert out2["values"]["obv"] is not None
    assert out2["values"]["pivots"] is not None
    assert out2["values"]["support"] is not None
    assert out2["values"]["resistance"] is not None


def test_anti_redundancy_scales_correlated_trend_votes(env: Path) -> None:
    cfg = load_indicator_settings(IndicatorConfig())
    cfg.enabled["supertrend"] = True
    cfg.indicators["supertrend"]["enabled"] = True
    cfg.weights = {"ema": 1.0, "macd": 1.0, "supertrend": 1.0, "rsi": 1.0, "bollinger": 1.0, "volume": 1.0, "adx": 1.0, "vwap": 1.0}
    cfg.anti_redundancy = True
    cfg.trend_family_secondary_weight_scale = 0.25
    candles = _candles(220)
    ind = compute_indicators(candles, cfg)
    # Force bullish trend-family with true EMA cross event + MACD flip
    vals = dict(ind["values"])
    vals["ema_9"] = 110.0
    vals["ema_20"] = 100.0
    vals["ema_crossover_bullish"] = True
    vals["ema_aligned_bullish"] = True
    vals["macd_hist"] = 1.0
    vals["macd_hist_cross_up"] = True
    vals["supertrend_direction"] = 1
    vals["rsi"] = 50.0
    vals["adx_regime"] = "trending"
    vals["plus_di"] = 30.0
    vals["minus_di"] = 10.0
    vals["price_vs_vwap"] = "above"
    vals["volume_ratio"] = 1.6
    vals["volume_breakout"] = True
    analysis = AnalysisSnapshot(symbol="BTC/USDT", indicators={"values": vals, "ready": True}, regression={}, ready=True, note="t")
    market = MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        volume={"ratio": 1.6},
        order_book={"spread_bps": 5},
        support_resistance={},
        note="t",
    )
    eng = SignalEngine(cfg, min_confirmations=2)
    sig = eng.generate(symbol="BTC/USDT", analysis=analysis, market=market)
    joined = " ".join(sig.reasons or ()) + " " + " ".join(sig.confirmations or ())
    assert "ema_crossover_bullish" in joined
    assert "corr_scaled" in joined  # MACD and/or Supertrend scaled after EMA


def test_admin_exposes_6_1_catalog(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candles = _candles(220)

    class FakeClient:
        def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200):
            return candles

    monkeypatch.setattr("spot_ta_bot.admin.modules.indicators.get_bot", lambda: None)
    monkeypatch.setattr("spot_ta_bot.admin.modules.indicators.BinancePublicClient", lambda: FakeClient())
    client = TestClient(app)
    r = client.get("/api/admin/indicators/?symbol=BTC/USDT&interval=5m", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["section"] == "6.1_required_indicators"
    assert "6.1_required_indicators" in body["sections"]
    assert "required_ema_9_20_50_200" in body["features"]
    assert "anti_redundancy_trend_family" in body["features"]
    assert "optional_stoch_rsi_supertrend_obv_pivots_sr" in body["features"]
    ids = {c["id"] for c in body["indicators"]}
    assert {"ema", "rsi", "macd", "bollinger", "atr", "adx", "volume", "vwap"} <= ids
    assert {"stoch_rsi", "supertrend", "obv", "pivots", "support_resistance"} <= ids
    by_id = {c["id"]: c for c in body["indicators"]}
    assert by_id["ema"]["params"]["ema_slow"] == 20
    assert by_id["rsi"]["params"]["rsi_buy_below"] == 30.0
    assert by_id["supertrend"]["enabled"] is False
    assert by_id["support_resistance"]["enabled"] is True
    assert float(by_id["adx"]["params"]["adx_trend_threshold"]) >= 25.0
    html = client.get("/").text
    assert "§6 / §6.1" in html or "6.1" in html


def test_catalog_entries_match_required_optional(env: Path) -> None:
    entries = default_indicator_entries()
    required = [k for k, v in entries.items() if v.get("required")]
    optional = [k for k, v in entries.items() if v.get("optional")]
    assert "ema" in required and "adx" in required and "vwap" in required
    assert "supertrend" in optional and entries["supertrend"]["enabled"] is False
    assert "support_resistance" in optional and entries["support_resistance"]["enabled"] is True
