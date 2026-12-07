"""PRD §5.1 — Linear Regression Trendline (auto drawing engine)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.regression import (
    DEFAULT_REGRESSION_TIMEFRAMES,
    RegressionConfig,
    compute_regression,
    least_squares_linear_regression,
    regression_drawing_overlay,
)


def _trend_candles(n: int = 120, slope: float = 0.5, base: float = 100.0) -> list[dict[str, float]]:
    out = []
    for i in range(n):
        c = base + slope * i
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": c - 0.1,
                "high": c + 0.2,
                "low": c - 0.2,
                "close": c,
                "volume": 10.0,
            }
        )
    return out


def test_defaults() -> None:
    cfg = RegressionConfig()
    assert cfg.source == "close"
    assert cfg.lookback == 100
    assert cfg.timeframes == DEFAULT_REGRESSION_TIMEFRAMES == ("15m", "1h", "5m")


def test_least_squares_perfect_line() -> None:
    ys = [10.0 + 2.0 * i for i in range(20)]
    fit = least_squares_linear_regression(ys)
    assert fit["ok"] is True
    assert fit["slope"] == pytest.approx(2.0, abs=1e-9)
    assert fit["intercept"] == pytest.approx(10.0, abs=1e-9)
    assert fit["r_squared"] == pytest.approx(1.0, abs=1e-9)
    assert fit["residual_std"] == pytest.approx(0.0, abs=1e-9)
    for i, yhat in enumerate(fit["predicted"]):
        assert yhat == pytest.approx(10.0 + 2.0 * i, abs=1e-9)


def test_compute_regression_5_1_outputs() -> None:
    candles = _trend_candles(120, slope=0.25)
    reg = compute_regression(candles, RegressionConfig(lookback=100, source="close"))
    assert reg["ready"] is True
    assert "5.1_linear_regression_trendline" in (reg.get("sections") or [reg["section"]])
    assert reg["method"] == "least_squares_linear_regression"
    assert "y_hat = b0 + b1 * x" in reg["formula"]
    assert reg["b0"] == pytest.approx(reg["intercept"])
    assert reg["b1"] == pytest.approx(reg["slope"])
    assert reg["b1"] == pytest.approx(0.25, abs=1e-6)
    assert reg["r_squared"] == pytest.approx(1.0, abs=1e-6)
    assert reg["residual_std"] == pytest.approx(0.0, abs=1e-6)
    assert reg["trend_direction"] == "up"
    assert "absolute" in reg["distance_to_regression"]
    assert "bps" in reg["distance_to_regression"]
    points = reg["regression_line"]["points"]
    assert len(points) == 100
    # Deterministic indexing: x = 0..n-1
    assert [p["x"] for p in points] == list(range(100))
    # Endpoint consistency with ŷ = b0 + b1*x
    assert points[0]["value"] == pytest.approx(reg["b0"], abs=1e-6)
    assert points[-1]["value"] == pytest.approx(reg["b0"] + reg["b1"] * 99, abs=1e-6)
    assert reg["auto_drawing"]["static_line"] is False
    assert reg["auto_drawing"]["continuous"] is True


def test_deterministic_same_path_chart_and_signals() -> None:
    candles = _trend_candles(110, slope=-0.1)
    cfg = RegressionConfig(lookback=100)
    a = compute_regression(candles, cfg)
    b = compute_regression(candles, cfg)
    assert a["b0"] == b["b0"]
    assert a["b1"] == b["b1"]
    assert a["r_squared"] == b["r_squared"]
    overlay = regression_drawing_overlay(candles, cfg)
    assert overlay["ready"] is True
    line = overlay["lines"]["regression"]
    assert len(line) == 100
    # Overlay values match compute_regression predicted series
    for p_line, p_raw in zip(line, a["regression_line"]["points"]):
        assert p_line["time"] == p_raw["time"]
        assert p_line["value"] == pytest.approx(p_raw["value"])


def test_downtrend_direction() -> None:
    candles = _trend_candles(100, slope=-0.4)
    reg = compute_regression(candles, RegressionConfig(lookback=80))
    assert reg["trend"] == "down"
    assert reg["b1"] < 0


def test_distance_to_line() -> None:
    candles = _trend_candles(100, slope=1.0, base=50.0)
    # Push last close away from the perfect line
    candles[-1]["close"] = candles[-1]["close"] + 5.0
    candles[-1]["high"] = candles[-1]["close"] + 0.1
    reg = compute_regression(candles, RegressionConfig(lookback=100, source="close"))
    dist = reg["distance_to_regression"]
    assert dist["absolute"] != 0
    assert dist["source_value"] == candles[-1]["close"]
    assert dist["predicted"] == pytest.approx(reg["b0"] + reg["b1"] * 99, abs=1e-6)


@pytest.fixture()
def reg_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("REG_LOOKBACK", "100")
    monkeypatch.setenv("REG_SOURCE", "close")
    return tmp_path


def test_admin_regression_api_and_ui(reg_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candles = _trend_candles(130, slope=0.2)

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
    monkeypatch.setattr("spot_ta_bot.modules.charting.get_bot", lambda: None)
    monkeypatch.setattr("spot_ta_bot.modules.charting.BinancePublicClient", lambda: FakeClient())

    client = TestClient(app)
    r = client.get(
        "/api/admin/regression/?symbol=BTC/USDT&interval=15m&lookback=100&primary_only=0",
        headers={"X-Admin-Password": "change-me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "5.2_regression_channel" in (body.get("sections") or [body["section"]])
    assert "5.3_regression_trend_analysis" in (body.get("sections") or [body["section"]])
    assert "5.4_regression_channel_trading_signals" in (body.get("sections") or [body["section"]])
    assert "5.5_regression_drawing_rules" in (body.get("sections") or [body["section"]])
    assert body["section"] in {
        "5.3_regression_trend_analysis",
        "5.4_regression_channel_trading_signals",
        "5.5_regression_drawing_rules",
    }
    assert body["defaults"]["lookback"] == 100
    assert body["defaults"]["source"] == "close"
    assert body["defaults"]["timeframes"] == ["15m", "1h", "5m"]
    assert "15m" in body["drawings_by_timeframe"]
    assert "15m" in body["drawings_by_timeframe"]
    assert "1h" in body["drawings_by_timeframe"]
    primary = body["primary"]
    assert primary["ready"] is True
    assert primary["r_squared"] == pytest.approx(1.0, abs=1e-5)
    assert len((primary["lines"] or {}).get("regression") or []) == 100
    assert "linear_regression_trendline" in body["features"]
    assert "deterministic_candle_indexing" in body["features"]
    assert isinstance(body.get("candlestick") or primary.get("candlestick"), list)
    assert len(body.get("candlestick") or primary.get("candlestick") or []) > 0

    # Fast admin path: only requested TF
    fast = client.get(
        "/api/admin/regression/?symbol=BTC/USDT&interval=15m&lookback=100&primary_only=1",
        headers={"X-Admin-Password": "change-me"},
    )
    assert fast.status_code == 200
    fj = fast.json()
    assert fj["primary_only"] is True
    assert list(fj["drawings_by_timeframe"].keys()) == ["15m"]

    html = client.get("/").text
    assert "Regression Channel" in html
    assert "ws/admin" in html or "ADMIN_LIVE" in html
    assert "Poll: off" in html or "auto_refresh_default" in html
    assert "view-regression" in html
    assert "reg-chart-box" in html
