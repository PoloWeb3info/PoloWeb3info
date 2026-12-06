"""PRD §4 — Professional Charting System."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules import charting


def _sample_candles(n: int = 80) -> list[dict[str, float]]:
    out = []
    px = 100.0
    for i in range(n):
        o = px
        c = px + (1 if i % 3 else -1) * 0.4
        h = max(o, c) + 0.2
        l = min(o, c) - 0.2
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 60_000,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 10.0 + i,
            }
        )
        px = c
    return out


def test_supported_timeframes() -> None:
    assert charting.SUPPORTED_TIMEFRAMES == ("1m", "3m", "5m", "15m", "30m", "1h", "4h", "1d")


def test_split_closed_and_forming() -> None:
    candles = _sample_candles(5)
    closed, forming = charting.split_closed_and_forming(candles)
    assert len(closed) == 4
    assert forming is not None
    assert forming["close"] == candles[-1]["close"]
    assert closed[-1]["close"] == candles[-2]["close"]


def test_analysis_candles_closed_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INTRABAR_STRATEGY_ENABLED", raising=False)
    candles = _sample_candles(10)
    used = charting.analysis_candles_for_signals(candles)
    assert len(used) == 9
    assert used[-1]["close"] == candles[-2]["close"]


def test_analysis_candles_intrabar_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INTRABAR_STRATEGY_ENABLED", "true")
    candles = _sample_candles(10)
    used = charting.analysis_candles_for_signals(candles)
    assert len(used) == 10
    assert used[-1]["close"] == candles[-1]["close"]


def test_build_chart_overlays_from_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("INTRABAR_STRATEGY_ENABLED", raising=False)
    candles = _sample_candles(120)

    class FakeClient:
        def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200):
            return candles[:limit]

        @property
        def monitor(self):
            class M:
                def as_dict(self):
                    return {"ok": True}

            return M()

    payload = charting.build_chart(
        symbol="BTC/USDT",
        interval="5m",
        limit=100,
        chart_type="candlestick",
        client=FakeClient(),  # type: ignore[arg-type]
    )
    assert payload["ok"] is True
    assert payload["section"] == "4_professional_charting"
    assert payload["candle_count_closed"] == 99
    assert payload["forming_candle"] is not None
    assert payload["forming_candle"]["note"] == "unfinished_candle_live_monitoring_only"
    assert payload["signal_policy"]["confirmed_from_closed_candles_only"] is True
    assert payload["signal_policy"]["intrabar_strategy_enabled"] is False
    assert len(payload["candlestick"]) == 100  # closed + forming for display
    assert payload["volume"]
    assert payload["line"]
    assert "ema_fast" in payload["indicators"]
    assert "regression_channel" in payload
    assert "support_resistance" in payload
    for feature in (
        "candlestick",
        "line",
        "volume",
        "multiple_timeframes",
        "indicator_overlays",
        "regression_channel",
        "support_resistance",
        "buy_sell_markers",
        "entry_sl_tp_lines",
        "trade_history_markers",
    ):
        assert feature in payload["features"]


def test_build_chart_rejects_bad_timeframe() -> None:
    with pytest.raises(ValueError, match="unsupported_timeframe"):
        charting.build_chart(symbol="BTC/USDT", interval="2h", client=object())  # type: ignore[arg-type]


@pytest.fixture()
def chart_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.delenv("INTRABAR_STRATEGY_ENABLED", raising=False)
    return tmp_path


def test_chart_api_and_ui(chart_env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    candles = _sample_candles(100)

    class FakeClient:
        def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200):
            return candles[:limit]

        @property
        def monitor(self):
            class M:
                def as_dict(self):
                    return {"ok": True}

            return M()

    monkeypatch.setattr(
        "spot_ta_bot.admin.modules.chart_analysis.get_bot",
        lambda: None,
    )
    monkeypatch.setattr(
        "spot_ta_bot.modules.charting.BinancePublicClient",
        lambda: FakeClient(),
    )
    monkeypatch.setattr(
        "spot_ta_bot.modules.charting.get_bot",
        lambda: None,
    )

    client = TestClient(app)
    r = client.get(
        "/api/admin/chart-analysis/?symbol=BTC/USDT&interval=15m&limit=80&chart_type=line",
        headers={"X-Admin-Password": "change-me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["title"] == "Professional Charting System"
    assert body["interval"] == "15m"
    assert body["chart_type"] == "line"
    assert body["signal_policy"]["confirmed_from_closed_candles_only"] is True

    bad = client.get(
        "/api/admin/chart-analysis/?interval=7m",
        headers={"X-Admin-Password": "change-me"},
    )
    assert bad.status_code == 400

    html = client.get("/").text
    assert "Professional Charting" in html
    assert "lightweight-charts" in html
    assert "view-chart" in html
    for tf in charting.SUPPORTED_TIMEFRAMES:
        assert tf in html
