"""PRD §5.5 — Regression Drawing Rules (rolling window, no-repaint)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression
from spot_ta_bot.modules.analysis.regression_drawing import apply_regression_drawing_rules
from spot_ta_bot.modules.analysis.regression_history import (
    commit_confirmed_signals,
    load_history,
)
from spot_ta_bot.modules.signals.regression_channel import detect_regression_channel_signals


def _candles(n: int = 120, start: float = 100.0) -> list[dict[str, float]]:
    out = []
    for i in range(n):
        noise = ((i % 7) - 3) * 0.3
        c = start + 0.35 * i + noise
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": c - 0.05,
                "high": c + 0.5,
                "low": c - 0.5,
                "close": c,
                "volume": 10.0 + (i % 5),
            }
        )
    return out


@pytest.fixture()
def hist_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("REGRESSION_SETTINGS_PATH", str(tmp_path / "regression_settings.json"))
    monkeypatch.setenv("REGRESSION_HISTORY_PATH", str(tmp_path / "regression_history.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_drawing_rules_payload_and_labels(hist_env: Path) -> None:
    candles = _candles(110)
    reg = compute_regression(candles, RegressionConfig(lookback=100, signals_enabled=True))
    assert reg["ready"] is True
    out = apply_regression_drawing_rules(
        symbol="BTC/USDT",
        interval="5m",
        closed_candles=candles,
        regression=reg,
        channel_signals={"signals": [], "active_codes": []},
        lookback=100,
        persist=True,
    )
    assert out["section"] == "5.5_regression_drawing_rules"
    assert "5.5_regression_drawing_rules" in out["sections"]
    dr = out["drawing_rules"]
    rules = dr["rules"]
    assert rules["auto_update_on_closed_candle"] is True
    assert rules["recalculate_on_lookback_change"] is True
    assert rules["draw_central_regression_line"] is True
    assert rules["draw_upper_lower_channel"] is True
    assert rules["identify_breakout_points"] is True
    assert rules["identify_retest_points"] is True
    assert rules["display_trend_labels"] is True
    assert rules["display_slope_and_r_squared"] is True
    assert rules["display_distance_from_baseline"] is True
    assert rules["save_historical_signal_and_drawing_data"] is True
    assert rules["rolling_historical_window"] is True
    assert rules["no_future_data_leakage"] is True
    assert rules["no_repaint_confirmed_signals"] is True
    assert dr["labels"] is not None
    assert dr["labels"]["text"]
    md = dr["metrics_display"]
    assert md["r_squared"] is not None
    assert md["slope_normalized_bps"] is not None or md["slope"] is not None
    assert "distance_bps" in md
    assert out["drawing_frame"] is not None
    assert out["drawing_frame"]["trigger"] == "closed_candle"


def test_lookback_change_trigger(hist_env: Path) -> None:
    candles = _candles(110)
    reg = compute_regression(candles, RegressionConfig(lookback=80))
    out = apply_regression_drawing_rules(
        symbol="ETH/USDT",
        interval="15m",
        closed_candles=candles,
        regression=reg,
        lookback=80,
        lookback_changed=True,
        persist=True,
    )
    assert out["drawing_rules"]["trigger"] == "lookback_change"
    assert out["drawing_frame"]["trigger"] == "lookback_change"


def test_breakout_and_retest_points(hist_env: Path) -> None:
    candles = _candles(100)
    reg = compute_regression(candles, RegressionConfig(lookback=100, signals_enabled=True))
    upper = float(reg["regression_channel"]["points"]["upper"][-1]["value"])
    candles[-1]["open"] = upper - 0.1
    candles[-1]["close"] = upper + 2.0
    candles[-1]["high"] = candles[-1]["close"] + 0.2
    candles[-1]["low"] = upper - 0.2
    candles[-1]["volume"] = 50.0
    signals = detect_regression_channel_signals(
        candles=candles,
        regression=reg,
        indicators={"values": {"rsi": 55.0, "macd_hist": 0.2}},
        market={"structure": {"trend": "uptrend"}, "volume": {"ratio": 2.0}},
        htf_trend="uptrend",
    )
    out = apply_regression_drawing_rules(
        symbol="BTC/USDT",
        interval="5m",
        closed_candles=candles,
        regression=reg,
        channel_signals=signals,
        lookback=100,
        persist=True,
    )
    dr = out["drawing_rules"]
    if "regression_breakout_up" in signals.get("breakout_candidates", []):
        assert any("breakout" in (p.get("code") or "") for p in dr["breakout_points"])
    assert isinstance(dr["retest_points"], list)


def test_no_repaint_confirmed_snapshots(hist_env: Path) -> None:
    candles = _candles(100)
    reg = compute_regression(candles, RegressionConfig(lookback=100))
    ts = int(candles[-1]["ts"] // 1000)
    signals = [
        {
            "code": "lower_channel_reclaim",
            "kind": "buy",
            "side_hint": "spot_buy",
            "reasons": ["test"],
        }
    ]
    first = commit_confirmed_signals(
        symbol="BTC/USDT",
        interval="5m",
        candle_close_ts=ts,
        signals=signals,
        regression=reg,
        closed_candle_only=True,
    )
    assert first["added"] == 1
    snap_id = first["snapshots"][0]["snapshot_id"]
    frozen_b0 = first["snapshots"][0]["calculation"]["b0"]
    frozen_draw = first["snapshots"][0]["drawing"]

    # Advance rolling window — mutate live regression coefficients
    reg2 = dict(reg)
    reg2["b0"] = float(reg["b0"] or 0) + 999.0
    reg2["b1"] = float(reg["b1"] or 0) + 1.0
    reg2["r_squared"] = 0.01
    second = commit_confirmed_signals(
        symbol="BTC/USDT",
        interval="5m",
        candle_close_ts=ts,
        signals=signals,
        regression=reg2,
        closed_candle_only=True,
    )
    assert second["added"] == 0
    assert second["skipped_existing"] == 1

    hist = load_history(limit=100)
    match = [s for s in hist["snapshots"] if s["snapshot_id"] == snap_id]
    assert len(match) == 1
    assert match[0]["calculation"]["b0"] == frozen_b0
    assert match[0]["drawing"] == frozen_draw
    assert match[0]["repaint_protected"] is True
    assert match[0]["calculation"]["no_future_leakage"] is True


def test_future_leakage_forbidden(hist_env: Path) -> None:
    candles = _candles(50)
    reg = compute_regression(candles, RegressionConfig(lookback=50))
    with pytest.raises(ValueError, match="future_leakage_forbidden"):
        commit_confirmed_signals(
            symbol="BTC/USDT",
            interval="5m",
            candle_close_ts=int(candles[-1]["ts"] // 1000),
            signals=[{"code": "x", "kind": "buy"}],
            regression=reg,
            closed_candle_only=False,
        )


def test_history_markers_from_snapshots(hist_env: Path) -> None:
    candles = _candles(100)
    reg = compute_regression(candles, RegressionConfig(lookback=100))
    ts = int(candles[-1]["ts"] // 1000)
    commit_confirmed_signals(
        symbol="BTC/USDT",
        interval="5m",
        candle_close_ts=ts,
        signals=[{"code": "lower_channel_reclaim", "kind": "buy"}],
        regression=reg,
    )
    out = apply_regression_drawing_rules(
        symbol="BTC/USDT",
        interval="5m",
        closed_candles=candles,
        regression=reg,
        channel_signals={"signals": []},
        lookback=100,
        persist=False,
    )
    markers = out["history_markers"]
    assert markers
    assert markers[0]["repaint_protected"] is True
    assert markers[0]["shape"] == "arrowUp"


def test_admin_history_endpoint(hist_env: Path) -> None:
    candles = _candles(80)
    reg = compute_regression(candles, RegressionConfig(lookback=80))
    apply_regression_drawing_rules(
        symbol="BTC/USDT",
        interval="5m",
        closed_candles=candles,
        regression=reg,
        channel_signals={
            "signals": [{"code": "regression_breakout_up", "kind": "buy"}],
        },
        lookback=80,
        persist=True,
    )
    client = TestClient(app)
    r = client.get(
        "/api/admin/regression/history",
        params={"symbol": "BTC/USDT", "interval": "5m"},
        headers={"X-Admin-Password": "change-me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["section"] == "5.5_regression_drawing_rules"
    assert body["rules"]["no_repaint_confirmed_signals"] is True
    assert body["rules"]["no_future_data_leakage"] is True
    assert len(body["signal_snapshots"]) >= 1
    assert len(body["drawing_frames"]) >= 1
    snap = body["signal_snapshots"][-1]
    assert "calculation" in snap
    assert "drawing" in snap
    assert snap["repaint_protected"] is True


def test_admin_status_includes_drawing_rules(hist_env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/regression/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["section"] == "5.5_regression_drawing_rules"
    assert "5.5_regression_drawing_rules" in body["sections"]
    assert "regression_drawing_rules" in body["features"]
    assert "no_repaint_confirmed_signals" in body["features"]
    assert "no_future_leakage" in body["features"]
