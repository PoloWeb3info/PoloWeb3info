"""PRD §5.3 — Automatic Regression Trend Analysis."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.regression import (
    RegressionConfig,
    classify_regression_trend,
    compute_regression,
    refine_regression_with_market_regime,
)


def _trend(n: int, slope: float, base: float = 100.0, noise: float = 0.0) -> list[dict[str, float]]:
    out = []
    for i in range(n):
        c = base + slope * i + ((i % 3) - 1) * noise
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": c - 0.05,
                "high": c + abs(slope) + 0.2,
                "low": c - abs(slope) - 0.2,
                "close": c,
                "volume": 10.0,
            }
        )
    return out


def test_bullish_not_raw_slope_alone() -> None:
    # Strong uptrend, price along/above line → bullish
    candles = _trend(120, slope=0.5, noise=0.02)
    reg = compute_regression(
        candles,
        RegressionConfig(lookback=100, min_slope_norm=1.0, min_r_squared=0.15, baseline_bias_frac=0.55),
    )
    assert reg["classification"] == "bullish"
    ta = reg["trend_analysis"]
    assert ta["slope_normalized"] > 0
    assert ta["fit_ok"] is True
    assert ta["price_vs_baseline"]["generally_above"] is True
    assert "positive_normalized_slope" in ta["reasons"]
    # Raw slope alone is not the only field — normalization present
    assert ta["normalization"] in {"price_bps", "atr"}
    assert "slope_normalized_bps" in ta


def test_bearish_classification() -> None:
    candles = _trend(120, slope=-0.5, base=200.0, noise=0.02)
    reg = compute_regression(
        candles,
        RegressionConfig(lookback=100, min_slope_norm=1.0, min_r_squared=0.15, baseline_bias_frac=0.55),
    )
    assert reg["classification"] == "bearish"
    assert reg["trend"] == "down"
    assert reg["trend_analysis"]["price_vs_baseline"]["generally_below"] is True


def test_sideways_near_zero_slope() -> None:
    candles = _trend(120, slope=0.0001, base=100.0, noise=0.4)
    reg = compute_regression(
        candles,
        RegressionConfig(lookback=100, sideways_slope_norm=0.75, min_slope_norm=1.5),
    )
    assert reg["classification"] == "sideways"
    assert reg["trend"] == "flat"
    reasons = reg["trend_analysis"]["reasons"]
    assert "slope_norm_near_zero" in reasons or "failed_directional_criteria" in reasons


def test_bullish_blocked_by_bearish_regime() -> None:
    candles = _trend(120, slope=0.4, noise=0.01)
    # Drop the last quarter hard to create local major bearish confirmation
    for i in range(90, 120):
        candles[i]["close"] = 100.0 - (i - 90) * 2.0
        candles[i]["high"] = candles[i]["close"] + 0.2
        candles[i]["low"] = candles[i]["close"] - 0.2
        candles[i]["open"] = candles[i]["close"]
    # Even if overall OLS might vary, force via market_regime downtrend on a clean uptrend set
    clean = _trend(120, slope=0.5, noise=0.01)
    reg = compute_regression(
        clean,
        RegressionConfig(
            lookback=100,
            min_slope_norm=1.0,
            min_r_squared=0.1,
            block_bullish_on_downtrend_regime=True,
            major_bearish_regime_bps=-50,
        ),
        market_regime="downtrend",
    )
    assert reg["classification"] == "sideways"
    assert reg["trend_analysis"]["major_bearish_confirmation"] is True
    assert "bullish_blocked_by_bearish_regime" in reg["trend_analysis"]["reasons"]


def test_atr_normalization_mode() -> None:
    candles = _trend(120, slope=0.3, noise=0.05)
    reg = compute_regression(
        candles,
        RegressionConfig(lookback=100, slope_normalize="atr", min_slope_norm=0.05, min_r_squared=0.1),
    )
    ta = reg["trend_analysis"]
    assert ta["normalization"] == "atr"
    assert ta["normalization_unit"] == "atr_per_bar"
    assert "slope_normalized_atr" in ta


def test_refine_with_market_structure() -> None:
    candles = _trend(120, slope=0.5, noise=0.01)
    reg = compute_regression(
        candles,
        RegressionConfig(lookback=100, min_slope_norm=1.0, min_r_squared=0.1),
    )
    assert reg["classification"] == "bullish"
    refined = refine_regression_with_market_regime(reg, {"trend": "downtrend"})
    assert refined["classification"] == "sideways"
    assert refined["trend_analysis"]["market_regime"] == "downtrend"


@pytest.fixture()
def reg_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("REGRESSION_SETTINGS_PATH", str(tmp_path / "regression_settings.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_exposes_classification(reg_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candles = _trend(130, slope=0.35, noise=0.02)

    class FakeClient:
        def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200):
            return candles[:limit]

        @property
        def monitor(self):
            class M:
                def as_dict(self):
                    return {"ok": True}

            return M()

    monkeypatch.setattr("spot_ta_bot.admin.modules.regression.get_bot", lambda: None)
    monkeypatch.setattr("spot_ta_bot.admin.modules.regression.BinancePublicClient", lambda: FakeClient())

    client = TestClient(app)
    r = client.get(
        "/api/admin/regression/?symbol=BTC/USDT&interval=5m&lookback=100",
        headers={"X-Admin-Password": "change-me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert "5.3_regression_trend_analysis" in (body.get("sections") or [])
    assert "5.5_regression_drawing_rules" in (body.get("sections") or [])
    assert body["section"] in {
        "5.3_regression_trend_analysis",
        "5.4_regression_channel_trading_signals",
        "5.5_regression_drawing_rules",
    }
    assert "automatic_regression_trend_analysis" in body["features"]
    assert "normalized_slope_price_or_atr" in body["features"]
    assert body["primary"]["classification"] in {"bullish", "bearish", "sideways"}
    assert "slope_normalized" in (body["primary"].get("trend_analysis") or {})
    assert "min_slope_norm" in body["admin_controls"]
    html = client.get("/").text
    assert "Slope normalize" in html
    assert "Min R²" in html
