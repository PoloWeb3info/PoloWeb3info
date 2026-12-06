"""PRD §5.4 — Regression Channel Trading Signals (Spot-only)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.regression import RegressionConfig, compute_regression
from spot_ta_bot.modules.signals.regression_channel import detect_regression_channel_signals


def _base_uptrend(n: int = 100, start: float = 100.0) -> list[dict[str, float]]:
    out = []
    for i in range(n):
        noise = ((i % 7) - 3) * 0.35
        c = start + 0.4 * i + noise
        out.append(
            {
                "ts": 1_700_000_000_000 + i * 300_000,
                "open": c - 0.05,
                "high": c + 0.55,
                "low": c - 0.55,
                "close": c,
                "volume": 10.0 + (i % 5),
            }
        )
    return out


def _with_channel(candles: list[dict[str, float]]) -> tuple[list[dict[str, float]], dict]:
    reg = compute_regression(candles, RegressionConfig(lookback=min(100, len(candles)), signals_enabled=True))
    assert reg["ready"] is True
    return candles, reg


def test_lower_channel_reclaim_buy() -> None:
    candles = _base_uptrend(100)
    candles, reg = _with_channel(candles)
    ch = reg["regression_channel"]
    lower = float(ch["points"]["lower"][-1]["value"])
    upper = float(ch["points"]["upper"][-1]["value"])
    mid = float(ch["points"]["middle"][-1]["value"])
    # Prev spikes below lower; current reclaim bullish inside
    candles[-2]["low"] = lower - 1.0
    candles[-2]["close"] = lower - 0.2
    candles[-2]["open"] = lower - 0.1
    candles[-2]["high"] = lower + 0.1
    candles[-1]["open"] = lower - 0.05
    candles[-1]["low"] = lower - 0.1
    candles[-1]["close"] = min(mid, lower + (upper - lower) * 0.3)
    candles[-1]["high"] = candles[-1]["close"] + 0.2
    # Recompute reg on modified last points? levels from original reg are fine for detector
    out = detect_regression_channel_signals(
        candles=candles,
        regression=reg,
        indicators={"values": {"rsi": 32.0, "macd_hist": 0.1}},
        market={"structure": {"trend": "uptrend"}, "volume": {"ratio": 1.0}},
        htf_trend="uptrend",
        rsi_buy_below=35.0,
    )
    codes = out["active_codes"]
    assert "lower_channel_reclaim" in codes
    assert "lower_channel_reclaim" in out["buy_candidates"]
    assert out["never_opens_short"] is True
    assert out["spot_only"] is True


def test_upper_channel_rejection_exit_no_short() -> None:
    candles = _base_uptrend(100)
    candles, reg = _with_channel(candles)
    upper = float(reg["regression_channel"]["points"]["upper"][-1]["value"])
    lower = float(reg["regression_channel"]["points"]["lower"][-1]["value"])
    candles[-2]["high"] = upper + 1.0
    candles[-2]["close"] = upper + 0.3
    candles[-2]["open"] = upper + 0.1
    candles[-2]["low"] = upper - 0.1
    candles[-1]["open"] = upper + 0.2
    candles[-1]["high"] = upper + 0.3
    candles[-1]["close"] = upper - (upper - lower) * 0.2  # back inside, bearish
    candles[-1]["low"] = candles[-1]["close"] - 0.1
    out = detect_regression_channel_signals(
        candles=candles,
        regression=reg,
        indicators={"values": {"rsi": 68.0, "macd_hist": -0.2}},
        market={"structure": {"trend": "uptrend"}, "volume": {"ratio": 1.1}},
    )
    assert "upper_channel_rejection" in out["active_codes"]
    assert "upper_channel_rejection" in out["exit_candidates"]
    sig = next(s for s in out["signals"] if s["code"] == "upper_channel_rejection")
    assert sig["kind"] == "exit"
    assert sig["side_hint"] == "spot_exit"
    assert sig["spot_opens_short"] is False
    assert "spot_exit_only_no_short" in sig["reasons"]


def test_breakout_up_candidate() -> None:
    candles = _base_uptrend(100)
    candles, reg = _with_channel(candles)
    upper = float(reg["regression_channel"]["points"]["upper"][-1]["value"])
    candles[-1]["open"] = upper - 0.1
    candles[-1]["close"] = upper + 2.0
    candles[-1]["high"] = candles[-1]["close"] + 0.2
    candles[-1]["low"] = upper - 0.2
    candles[-1]["volume"] = 50.0
    out = detect_regression_channel_signals(
        candles=candles,
        regression=reg,
        indicators={"values": {"rsi": 55.0, "macd_hist": 0.2}},
        market={"structure": {"trend": "uptrend"}, "volume": {"ratio": 2.0}},
        htf_trend="uptrend",
    )
    assert "regression_breakout_up" in out["breakout_candidates"]


def test_breakout_down_is_exit_not_short() -> None:
    candles = _base_uptrend(100)
    candles, reg = _with_channel(candles)
    lower = float(reg["regression_channel"]["points"]["lower"][-1]["value"])
    candles[-1]["open"] = lower + 0.2
    candles[-1]["close"] = lower - 2.0
    candles[-1]["high"] = lower + 0.3
    candles[-1]["low"] = candles[-1]["close"] - 0.2
    candles[-1]["volume"] = 50.0
    out = detect_regression_channel_signals(
        candles=candles,
        regression=reg,
        indicators={"values": {"rsi": 40.0, "macd_hist": -0.3}},
        market={"structure": {"trend": "downtrend"}, "volume": {"ratio": 2.0}},
    )
    assert "regression_breakout_down" in out["breakout_candidates"]
    sig = next(s for s in out["signals"] if s["code"] == "regression_breakout_down")
    assert sig["side_hint"] == "spot_exit"
    assert sig["spot_opens_short"] is False


def test_retest_support_continuation() -> None:
    candles = _base_uptrend(100)
    candles, reg = _with_channel(candles)
    upper = float(reg["regression_channel"]["points"]["upper"][-1]["value"])
    # Prior break above
    candles[-5]["close"] = upper + 1.5
    candles[-5]["high"] = upper + 1.8
    candles[-5]["open"] = upper + 0.5
    candles[-5]["low"] = upper + 0.2
    # Current retest upper as support, bullish close
    candles[-1]["low"] = upper - 0.05
    candles[-1]["open"] = upper - 0.02
    candles[-1]["close"] = upper + 0.3
    candles[-1]["high"] = upper + 0.5
    out = detect_regression_channel_signals(
        candles=candles,
        regression=reg,
        indicators={"values": {"rsi": 52.0}},
        market={"structure": {"trend": "uptrend"}, "volume": {"ratio": 1.1}},
    )
    assert "regression_retest_support" in out["active_codes"]


def test_reversal_warning() -> None:
    # Build early up then late down to flip slope and cross mid
    candles = []
    px = 100.0
    for i in range(60):
        px += 0.8
        candles.append(
            {"ts": 1_700_000_000_000 + i * 60_000, "open": px - 0.1, "high": px + 0.2, "low": px - 0.2, "close": px, "volume": 10}
        )
    for i in range(60, 120):
        px -= 1.0
        candles.append(
            {
                "ts": 1_700_000_000_000 + i * 60_000,
                "open": px + 0.2,
                "high": px + 0.3,
                "low": px - 0.3,
                "close": px,
                "volume": 12,
            }
        )
    reg = compute_regression(candles, RegressionConfig(lookback=100))
    mid = float(reg["regression_channel"]["points"]["middle"][-1]["value"])
    # Force baseline cross on last two bars
    candles[-2]["close"] = mid + 1.0
    candles[-2]["open"] = mid + 0.5
    candles[-1]["close"] = mid - 1.0
    candles[-1]["open"] = mid - 0.2
    candles[-1]["high"] = mid
    candles[-1]["low"] = mid - 1.2
    reg["classification"] = "bullish"
    reg["trend_analysis"] = {**(reg.get("trend_analysis") or {}), "classification": "bullish"}
    out = detect_regression_channel_signals(
        candles=candles,
        regression=reg,
        indicators={"values": {"rsi": 45.0, "macd_hist": -0.5}},
        market={"structure": {"trend": "downtrend"}, "volume": {"ratio": 1.3}},
    )
    assert "regression_trend_reversal_warning" in out["warnings"]
    sig = next(s for s in out["signals"] if s["code"] == "regression_trend_reversal_warning")
    assert sig["side_hint"] == "warn_exit"
    assert "evaluate_existing_position_exit" in sig["reasons"]


def test_disabled_when_signals_off() -> None:
    candles = _base_uptrend(80)
    _, reg = _with_channel(candles)
    out = detect_regression_channel_signals(candles=candles, regression=reg, enabled=False)
    assert out["ok"] is True
    assert out["signals"] == []
    assert out["reason"] == "regression_signals_disabled"


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("REGRESSION_SETTINGS_PATH", str(tmp_path / "regression_settings.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_signals_catalog(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/signals/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["spot_only"] is True
    assert body["never_opens_short"] is True
    codes = {x["code"] for x in body["signal_catalog"]}
    assert "lower_channel_reclaim" in codes
    assert "upper_channel_rejection" in codes
    assert "regression_breakout_up" in codes
    assert "regression_trend_reversal_warning" in codes
