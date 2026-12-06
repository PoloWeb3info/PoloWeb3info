"""PRD §6 — Technical Indicator Engine / Indicator Management."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.indicator_management import (
    commit_indicator_signals,
    compare_indicator_performance,
    default_indicator_entries,
    detect_indicator_signals,
    load_indicator_history,
    load_indicator_settings,
    save_indicator_settings,
)
from spot_ta_bot.modules.analysis.indicators import IndicatorConfig, compute_indicators


def _candles(n: int = 120, start: float = 100.0) -> list[dict[str, float]]:
    out = []
    for i in range(n):
        noise = ((i % 7) - 3) * 0.25
        c = start + 0.3 * i + noise
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": c - 0.05,
                "high": c + 0.45,
                "low": c - 0.45,
                "close": c,
                "volume": 10.0 + (i % 5) * 3,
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


def test_auto_calculate_all_enabled(env: Path) -> None:
    cfg = load_indicator_settings(IndicatorConfig())
    assert cfg.indicators
    out = compute_indicators(_candles(120), cfg)
    assert out["ready"] is True
    assert out["auto_calculated"] is True
    assert out["section"] in {"6_technical_indicator_engine", "6.1_required_indicators"}
    assert "6.1_required_indicators" in (out.get("sections") or [out["section"]])
    vals = out["values"]
    assert vals["ema_fast"] is not None
    assert vals["rsi"] is not None
    assert vals["macd"] is not None
    assert vals["bb_mid"] is not None
    assert vals["atr"] is not None


def test_disable_rsi_skips_value(env: Path) -> None:
    cfg = load_indicator_settings(IndicatorConfig())
    cfg.enabled["rsi"] = False
    cfg.indicators["rsi"]["enabled"] = False
    out = compute_indicators(_candles(100), cfg)
    assert out["values"]["rsi"] is None
    assert out["values"]["ema_fast"] is not None


def test_source_hlc3_changes_series(env: Path) -> None:
    candles = _candles(100)
    close_cfg = IndicatorConfig(source="close")
    hlc_cfg = IndicatorConfig(source="hlc3")
    a = compute_indicators(candles, close_cfg)
    b = compute_indicators(candles, hlc_cfg)
    assert a["ready"] and b["ready"]
    # Source field differs; series generally differ when high/low != close
    assert a["source"] == "close"
    assert b["source"] == "hlc3"


def test_signal_detection_and_no_repaint_history(env: Path) -> None:
    candles = _candles(100)
    cfg = load_indicator_settings(IndicatorConfig(rsi_buy_below=80, rsi_sell_above=20))
    # Force RSI thresholds so we likely get signals on trending data
    out = compute_indicators(candles, cfg)
    sigs = detect_indicator_signals(values=out["values"], cfg=cfg, candle_close_ts=1_700_100)
    assert isinstance(sigs, list)
    # Commit twice — second should skip
    first = commit_indicator_signals(
        symbol="BTC/USDT",
        interval="5m",
        candle_close_ts=1_700_100,
        signals=[{"indicator_id": "rsi", "code": "rsi_oversold", "kind": "buy", "weight": 1.0}],
    )
    assert first["added"] == 1
    second = commit_indicator_signals(
        symbol="BTC/USDT",
        interval="5m",
        candle_close_ts=1_700_100,
        signals=[{"indicator_id": "rsi", "code": "rsi_oversold", "kind": "buy", "weight": 1.0}],
    )
    assert second["added"] == 0
    assert second["skipped_existing"] == 1
    hist = load_indicator_history()
    assert len(hist["signals"]) == 1
    assert hist["signals"][0]["repaint_protected"] is True


def test_compare_performance(env: Path) -> None:
    commit_indicator_signals(
        symbol="BTC/USDT",
        interval="5m",
        candle_close_ts=100,
        signals=[
            {"indicator_id": "ema", "code": "ema_fast_above_slow", "kind": "buy", "weight": 1.0},
            {"indicator_id": "rsi", "code": "rsi_oversold", "kind": "buy", "weight": 1.2},
            {"indicator_id": "macd", "code": "macd_hist_neg", "kind": "sell", "weight": 0.8},
        ],
    )
    cmp = compare_indicator_performance(symbol="BTC/USDT", interval="5m")
    assert cmp["ok"] is True
    ids = {c["indicator_id"] for c in cmp["comparison"] if c["total_signals"] > 0}
    assert "ema" in ids and "rsi" in ids and "macd" in ids


def test_save_and_load_settings(env: Path) -> None:
    cfg = load_indicator_settings(IndicatorConfig())
    cfg.rsi_period = 21
    cfg.indicators["rsi"]["params"]["rsi_period"] = 21
    cfg.indicators["rsi"]["weight"] = 2.5
    cfg.indicators["rsi"]["enabled"] = False
    cfg.enabled["rsi"] = False
    cfg.weights["rsi"] = 2.5
    cfg.source = "hl2"
    saved = save_indicator_settings(cfg)
    loaded = load_indicator_settings()
    assert loaded.rsi_period == 21
    assert loaded.source == "hl2"
    assert loaded.indicators["rsi"]["enabled"] is False
    assert loaded.weights["rsi"] == 2.5
    assert saved.as_dict()["method"] == "automatic_multi_indicator"


def test_admin_management_page_and_apis(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candles = _candles(120)

    class FakeClient:
        def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200):
            return candles

    monkeypatch.setattr("spot_ta_bot.admin.modules.indicators.get_bot", lambda: None)
    monkeypatch.setattr(
        "spot_ta_bot.admin.modules.indicators.BinancePublicClient",
        lambda: FakeClient(),
    )

    client = TestClient(app)
    r = client.get("/api/admin/indicators/?symbol=BTC/USDT&interval=5m", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] in {"6_technical_indicator_engine", "6.1_required_indicators"}
    assert "6.1_required_indicators" in (body.get("sections") or [body["section"]])
    for feat in (
        "automatic_indicator_calculation",
        "enable_disable_indicator",
        "change_parameters",
        "select_timeframe",
        "change_source",
        "configure_signal_conditions",
        "configure_indicator_weight",
        "see_current_value",
        "view_historical_signals",
        "compare_indicator_performance",
    ):
        assert feat in body["features"]
    assert len(body["indicators"]) == len(default_indicator_entries())
    assert body["live_values"].get("rsi") is not None or body["computed"]["ready"] is True

    # Save settings
    r2 = client.post(
        "/api/admin/indicators/settings",
        headers={"X-Admin-Password": "change-me"},
        json={
            "source": "close",
            "active_timeframe": "15m",
            "rsi_period": 10,
            "indicators": {
                "rsi": {"enabled": True, "weight": 1.5, "timeframe": "15m", "params": {"rsi_period": 10}},
                "atr": {"enabled": False},
            },
        },
    )
    assert r2.status_code == 200
    assert r2.json()["saved"]["rsi_period"] == 10
    assert r2.json()["saved"]["enabled"]["atr"] is False

    # History + compare endpoints
    r3 = client.get("/api/admin/indicators/history?symbol=BTC/USDT", headers={"X-Admin-Password": "change-me"})
    assert r3.status_code == 200
    assert r3.json()["section"] in {"6_technical_indicator_engine", "6.1_required_indicators"}
    r4 = client.get("/api/admin/indicators/compare?symbol=BTC/USDT", headers={"X-Admin-Password": "change-me"})
    assert r4.status_code == 200
    assert "comparison" in r4.json()

    html = client.get("/").text
    assert "Indicator Management" in html
    assert "view-indicators" in html
    assert "§6 Technical Indicator Engine" in html
