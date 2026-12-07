"""PRD §8 — Multi-Timeframe Analysis (sync + confluence + HTF veto)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.multi_timeframe import (
    MultiTimeframeConfig,
    analyze_multi_timeframe,
    apply_mtf_to_signal,
    candle_close_ms,
    synchronize_closed_candles,
)
from spot_ta_bot.modules.signals.engine import TradeSignal


def _bars(
    n: int,
    interval_ms: int,
    *,
    end_close_ms: int,
    drift: float = 0.08,
    start_price: float = 100.0,
) -> list[dict[str, float]]:
    """Build candles whose last closed bar ends at end_close_ms (+ 1 forming)."""
    # last closed open = end_close_ms - interval_ms
    last_closed_open = end_close_ms - interval_ms
    first_open = last_closed_open - (n - 1) * interval_ms
    out: list[dict[str, float]] = []
    price = start_price
    for i in range(n):
        price += drift
        ts = first_open + i * interval_ms
        out.append(
            {
                "ts": float(ts),
                "open": price - 0.05,
                "high": price + 0.4,
                "low": price - 0.4,
                "close": price,
                "volume": 12.0 + (i % 7),
            }
        )
    # Append forming candle (not yet closed)
    price += drift * 0.3
    out.append(
        {
            "ts": float(end_close_ms),
            "open": price - 0.02,
            "high": price + 0.1,
            "low": price - 0.1,
            "close": price,
            "volume": 5.0,
        }
    )
    return out


def _aligned_mtf(*, end_ms: int = 1_700_100_000_000, bullish: bool = True) -> dict[str, list[dict[str, float]]]:
    drift = 0.12 if bullish else -0.12
    return {
        "30m": _bars(180, 1_800_000, end_close_ms=end_ms, drift=drift * 2),
        "15m": _bars(200, 900_000, end_close_ms=end_ms, drift=drift),
        "1h": _bars(180, 3_600_000, end_close_ms=end_ms, drift=drift * 3),
        "5m": _bars(220, 300_000, end_close_ms=end_ms, drift=drift * 0.4),
        "1m": _bars(240, 60_000, end_close_ms=end_ms, drift=drift * 0.1),
    }


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_synchronize_trims_ltf_to_shared_closed_end() -> None:
    # 1h last closed ends earlier than 5m → sync to 1h end; later 5m bars dropped
    end_1h = 1_700_000_000_000
    end_5m = end_1h + 900_000  # three extra closed 5m bars after 1h close
    by = {
        "1h": _bars(80, 3_600_000, end_close_ms=end_1h, drift=0.1),
        "15m": _bars(100, 900_000, end_close_ms=end_1h, drift=0.05),
        "5m": _bars(120, 300_000, end_close_ms=end_5m, drift=0.02),
    }
    sync = synchronize_closed_candles(by, required=("1h", "15m", "5m"))
    assert sync["ok"] is True
    assert sync["sync_ts_ms"] == end_1h
    for tf, series in sync["series"].items():
        for c in series:
            assert candle_close_ms(c, tf) <= end_1h
    # 5m had closed bars beyond 1h close — they must be trimmed
    assert sync["meta"]["5m"]["dropped_after_sync"] >= 1
    assert sync["meta"]["5m"]["forming_excluded_from_analysis"] is True


def test_never_includes_forming_candle() -> None:
    by = _aligned_mtf()
    sync = synchronize_closed_candles(by, required=("1h", "15m", "5m"))
    for tf, series in sync["series"].items():
        raw = by[tf]
        # last raw candle is forming — must not appear in synced series
        assert series[-1]["ts"] != raw[-1]["ts"]


def test_analyze_multi_timeframe_ready_and_features() -> None:
    out = analyze_multi_timeframe(_aligned_mtf(bullish=True), cfg=MultiTimeframeConfig())
    assert out["ready"] is True
    assert out["section"] == "8_multi_timeframe_analysis"
    assert out["sync"]["no_mix_completed_ltf_with_incomplete_htf"] is True
    assert out["sync"]["forming_excluded"] is True
    for feat in (
        "multi_timeframe_analysis",
        "tf_30m_main_direction",
        "tf_15m_main_entry_confirmation",
        "trade_signals_15m_30m_only",
        "synchronized_closed_candles",
        "htf_bearish_veto_or_score_penalty",
        "buy_confluence_evaluation",
    ):
        assert feat in out["features"]
    assert "30m" in out["timeframes"] and "15m" in out["timeframes"]
    assert out["config"]["direction_timeframe"] == "30m"
    assert out["config"]["entry_timeframe"] == "15m"
    assert "confluence" in out


def test_strong_30m_bearish_vetoes_buy() -> None:
    # Force confluence with bullish 15m but strongly bearish 30m direction
    from spot_ta_bot.modules.analysis.multi_timeframe import evaluate_buy_confluence

    cfg = MultiTimeframeConfig(htf_strong_bearish_blocks_buy=True, min_buy_confluence=3)
    frames = {
        "30m": {
            "ready": True,
            "bias": {"bias": "bearish", "strength": "strong", "strong_bearish": True, "pullback": False},
        },
        "15m": {
            "ready": True,
            "bias": {
                "bias": "bullish",
                "strength": "moderate",
                "ema_alignment_bullish": True,
                "rsi_bullish_recovery": True,
                "pullback": False,
            },
            "indicators": {
                "values": {
                    "rsi": 42,
                    "ema_trend": "bullish",
                    "volume_ratio": 1.5,
                    "volume_breakout": True,
                    "ema_pullback_near_20": True,
                }
            },
            "regression": {"near_lower": True, "buy_candidates": ["lower_channel_reclaim"]},
        },
    }
    conf = evaluate_buy_confluence(frames, cfg)
    assert conf["veto"] is True
    assert conf["buy_candidate"] is False
    assert "30m_strongly_bearish" in (conf["veto_reason"] or "")


def test_1h_bearish_does_not_block_when_30m_15m_bullish() -> None:
    """Pipeline upgrade: 1h is not a trade TF — only 30m/15m authorize."""
    from spot_ta_bot.modules.analysis.multi_timeframe import evaluate_buy_confluence

    cfg = MultiTimeframeConfig(htf_strong_bearish_blocks_buy=True, min_buy_confluence=3)
    frames = {
        "30m": {
            "ready": True,
            "bias": {"bias": "bullish", "strength": "moderate", "strong_bearish": False},
        },
        "15m": {
            "ready": True,
            "bias": {
                "bias": "bullish",
                "strength": "moderate",
                "ema_alignment_bullish": True,
                "rsi_bullish_recovery": True,
                "pullback": True,
            },
            "indicators": {
                "values": {
                    "rsi": 45,
                    "ema_trend": "bullish",
                    "volume_ratio": 1.6,
                    "volume_breakout": True,
                    "ema_pullback_near_20": True,
                }
            },
            "regression": {"near_lower": True, "buy_candidates": ["lower_channel_reclaim"]},
        },
        "1h": {
            "ready": True,
            "bias": {"bias": "bearish", "strength": "strong", "strong_bearish": True},
        },
    }
    conf = evaluate_buy_confluence(frames, cfg)
    assert conf["veto"] is False
    assert conf["buy_candidate"] is True


def test_apply_mtf_veto_blocks_buy_signal() -> None:
    scored = {
        "action": "buy",
        "allow_trade": True,
        "score": 72.0,
        "confidence": 0.72,
        "reasons": ["base"],
        "confirmations": ["a", "b", "c"],
        "required_confirmations": 3,
        "signal": TradeSignal(
            action="buy",
            symbol="BTC/USDT",
            confidence=0.72,
            reasons=("base",),
            allow_trade=True,
            confirmations=("a", "b", "c"),
            required_confirmations=3,
        ),
    }
    mtf = {
        "ready": True,
        "sync": {"sync_ts_ms": 1},
        "direction": {"bias": "bearish", "strength": "strong"},
        "confirmation": {"bias": "bullish"},
        "entry": {"bias": "bullish"},
        "confluence": {
            "veto": True,
            "veto_reason": "1h_strongly_bearish_blocks_ltf_buy",
            "score_scale": 0.0,
            "buy_candidate": False,
            "score": 0,
        },
    }
    out = apply_mtf_to_signal(scored, mtf)
    assert out["action"] == "hold"
    assert out["allow_trade"] is False
    assert out["signal"].action == "hold"
    assert any("mtf_veto" in r for r in out["reasons"])


def test_admin_multi_timeframe_api(env: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    by = _aligned_mtf()

    class FakeClient:
        def fetch_klines(self, symbol: str, interval: str = "5m", limit: int = 200):
            return list(by.get(interval) or by["5m"])[:limit]

    monkeypatch.setattr("spot_ta_bot.admin.modules.multi_timeframe.get_bot", lambda: None)
    monkeypatch.setattr(
        "spot_ta_bot.admin.modules.multi_timeframe.BinancePublicClient",
        lambda: FakeClient(),
    )
    client = TestClient(app)
    r = client.get(
        "/api/admin/multi-timeframe/?symbol=BTC/USDT",
        headers={"X-Admin-Password": "change-me"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "8_multi_timeframe_analysis"
    assert body["analysis"]["ready"] is True
    assert body["analysis"]["sync"]["forming_excluded"] is True
    assert "synchronized_closed_candles" in body["features"]


def test_admin_mtf_settings_roundtrip(env: Path) -> None:
    client = TestClient(app)
    r = client.post(
        "/api/admin/multi-timeframe/settings",
        headers={"X-Admin-Password": "change-me"},
        json={"min_buy_confluence": 5, "htf_strong_bearish_blocks_buy": True, "htf_conflict_score_scale": 0.4},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["saved"]["min_buy_confluence"] == 5
    assert body["saved"]["htf_conflict_score_scale"] == 0.4
