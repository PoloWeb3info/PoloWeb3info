"""PRD §5.2 — Automatic Regression Channel Drawing."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.regression import (
    RegressionConfig,
    compute_regression,
    load_regression_settings,
    regression_drawing_overlay,
    save_regression_settings,
)


def _candles(n: int = 120, slope: float = 0.3, base: float = 100.0) -> list[dict[str, float]]:
    out = []
    for i in range(n):
        # Add small noise so residual σ > 0
        noise = (i % 5 - 2) * 0.15
        c = base + slope * i + noise
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": c - 0.05,
                "high": c + 0.25,
                "low": c - 0.25,
                "close": c,
                "volume": 10.0,
            }
        )
    return out


def test_channel_defaults() -> None:
    cfg = RegressionConfig()
    assert cfg.upper_deviation == 2.0
    assert cfg.lower_deviation == 2.0
    assert cfg.lookback == 100
    assert cfg.source == "close"
    assert cfg.channel_enabled is True


def test_three_line_channel_follows_middle() -> None:
    candles = _candles(120)
    cfg = RegressionConfig(lookback=100, upper_deviation=2.0, lower_deviation=2.0)
    reg = compute_regression(candles, cfg)
    assert reg["ready"] is True
    assert "5.2_regression_channel" in (reg.get("sections") or [reg["section"]])
    ch = reg["regression_channel"]
    mid = ch["points"]["middle"]
    up = ch["points"]["upper"]
    lo = ch["points"]["lower"]
    assert len(mid) == len(up) == len(lo) == 100
    sigma = reg["residual_std"]
    assert sigma > 0
    for m, u, l in zip(mid, up, lo):
        assert u["value"] == pytest.approx(m["value"] + 2.0 * sigma, abs=1e-6)
        assert l["value"] == pytest.approx(m["value"] - 2.0 * sigma, abs=1e-6)
        assert u["time"] == m["time"] == l["time"]
    assert reg["auto_drawing"]["channel_lines"] == 3


def test_asymmetric_deviations() -> None:
    candles = _candles(110)
    cfg = RegressionConfig(lookback=100, upper_deviation=1.5, lower_deviation=2.5)
    reg = compute_regression(candles, cfg)
    sigma = reg["residual_std"]
    mid = reg["regression_channel"]["points"]["middle"][-1]["value"]
    up = reg["regression_channel"]["points"]["upper"][-1]["value"]
    lo = reg["regression_channel"]["points"]["lower"][-1]["value"]
    assert up == pytest.approx(mid + 1.5 * sigma, abs=1e-6)
    assert lo == pytest.approx(mid - 2.5 * sigma, abs=1e-6)


def test_visibility_hides_channel_lines() -> None:
    candles = _candles(110)
    cfg = RegressionConfig(lookback=100, channel_enabled=True, show_channel=False, show_regression_line=True)
    overlay = regression_drawing_overlay(candles, cfg)
    assert overlay["lines"]["regression"]
    assert overlay["lines"]["channel_upper"] == []
    assert overlay["lines"]["channel_lower"] == []

    cfg2 = RegressionConfig(lookback=100, channel_enabled=False, show_channel=True, show_regression_line=False)
    overlay2 = regression_drawing_overlay(candles, cfg2)
    assert overlay2["lines"]["regression"] == []
    assert overlay2["lines"]["channel_upper"] == []


def test_settings_persist(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("REGRESSION_SETTINGS_PATH", str(tmp_path / "regression_settings.json"))
    saved = save_regression_settings(
        RegressionConfig(
            lookback=80,
            upper_deviation=1.2,
            lower_deviation=2.8,
            source="hlc3",
            channel_enabled=False,
            signals_enabled=False,
            active_timeframe="15m",
        )
    )
    assert saved.upper_deviation == 1.2
    loaded = load_regression_settings(RegressionConfig())
    assert loaded.lookback == 80
    assert loaded.upper_deviation == 1.2
    assert loaded.lower_deviation == 2.8
    assert loaded.source == "hlc3"
    assert loaded.channel_enabled is False
    assert loaded.signals_enabled is False
    assert loaded.active_timeframe == "15m"


@pytest.fixture()
def reg_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("REGRESSION_SETTINGS_PATH", str(tmp_path / "regression_settings.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_settings_and_channel_api(reg_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candles = _candles(130)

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
    post = client.post(
        "/api/admin/regression/settings",
        headers={"X-Admin-Password": "change-me"},
        json={
            "lookback": 100,
            "upper_deviation": 2.0,
            "lower_deviation": 2.0,
            "source": "close",
            "channel_enabled": True,
            "show_regression_line": True,
            "show_channel": True,
            "signals_enabled": True,
            "active_timeframe": "5m",
        },
    )
    assert post.status_code == 200
    assert post.json()["saved"] is True
    assert post.json()["settings"]["upper_deviation"] == 2.0

    r = client.get(
        "/api/admin/regression/?symbol=BTC/USDT&interval=5m",
        headers={"X-Admin-Password": "change-me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert "5.3_regression_trend_analysis" in (body.get("sections") or [body["section"]])
    assert "5.4_regression_channel_trading_signals" in (body.get("sections") or [body["section"]])
    assert "5.5_regression_drawing_rules" in (body.get("sections") or [body["section"]])
    assert body["section"] in {
        "5.3_regression_trend_analysis",
        "5.4_regression_channel_trading_signals",
        "5.5_regression_drawing_rules",
    }
    assert body["defaults"]["upper_deviation"] == 2.0
    assert body["defaults"]["lower_deviation"] == 2.0
    assert "channel_enabled" in body["admin_controls"]
    assert "signals_enabled" in body["admin_controls"]
    lines = body["primary"]["lines"]
    assert len(lines["regression"]) == 100
    assert len(lines["channel_upper"]) == 100
    assert len(lines["channel_lower"]) == 100
    assert "automatic_regression_channel" in body["features"]
    assert "admin_regression_signals_toggle" in body["features"]

    html = client.get("/").text
    assert "Enable Regression Channel" in html
    assert "Upper Deviation" in html
    assert "Lower Deviation" in html
    assert "Regression Signals" in html
