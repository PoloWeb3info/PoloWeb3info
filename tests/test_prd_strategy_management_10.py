"""PRD §10 — Strategy Management (A–D + dedupe + admin page)."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.strategy_management import (
    STRATEGY_IDS,
    build_strategy_submissions,
    catalog_summary,
    default_catalog,
    evaluate_all_strategies,
    evaluate_strategy_a,
    load_strategies,
    save_strategies,
    set_strategy_enabled,
)


def test_four_strategies_in_catalog(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    cat = default_catalog()
    assert len(cat["strategies"]) == 4
    assert list(cat["strategies"]) == list(STRATEGY_IDS)
    for sid in STRATEGY_IDS:
        s = cat["strategies"][sid]
        assert s["enabled"] is True
        assert s["entry_conditions"]
        assert s["exit_conditions"]
        assert s["timeframes"]
        assert s["indicator_parameters"]
        assert "min_signal_score" in s
        assert "risk_reward" in s
        assert "historical_performance" in s
        assert "paper_trading_stats" in s
    assert cat["dedupe"]["mode"] == "single_winner"


def _analysis_for_a() -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": 100.0,
                "ema_20": 101.0,
                "ema_50": 99.0,
                "ema_pullback_near_20": True,
                "rsi": 42.0,
                "rsi_rising": True,
                "macd_hist": 0.2,
                "bullish_candle": True,
            },
        },
        regression={"ready": True, "classification": "bullish", "trend": "up"},
    )


def _market() -> MarketSnapshot:
    return MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        market_structure={"trend": "uptrend", "bos": [{"direction": "bullish"}]},
        support_resistance={"resistance": [99.0], "support": [95.0]},
        volume={"ratio": 1.8},
        order_book={"spread_bps": 2.0, "depth_quote": 80_000},
    )


def _mtf_bull() -> dict:
    return {
        "ready": True,
        "direction": {"bias": "bullish"},
        "confirmation": {"bias": "bullish"},
        "entry": {"bias": "bullish", "pullback": True},
        "confluence": {"buy_candidate": True},
    }


def test_strategy_a_valid_setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    cfg = load_strategies()["strategies"]["strategy_a_ema_rsi_pullback"]
    cfg["_equity_usdt"] = 100.0
    ev = evaluate_strategy_a(analysis=_analysis_for_a(), market=_market(), mtf=_mtf_bull(), cfg=cfg)
    assert ev.valid is True
    assert all(c.passed for c in ev.conditions)


def test_dedupe_single_winner(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    # Classic multi-strategy dedupe (A/B allowed). VBR strict C-only is covered separately.
    monkeypatch.setenv("VBR_STRICT_STRATEGY", "0")
    # Craft analysis that can light up B as well (near lower + reclaim)
    analysis = _analysis_for_a()
    analysis.regression = {
        "ready": True,
        "classification": "bullish",
        "trend": "up",
        "near_lower": True,
        "channel_position": 0.1,
        "channel_signals": {"buy_candidates": ["lower_channel_reclaim"], "active_codes": ["lower_channel_reclaim"]},
    }
    market = _market()
    market.volume = {"ratio": 1.2}
    out = evaluate_all_strategies(
        analysis=analysis,
        market=market,
        mtf=_mtf_bull(),
        equity_usdt=100.0,
    )
    assert out["any_primary_setup"] is True
    assert out["winner"] is not None
    # Even if multiple valid, only one winner and suppressed listed
    if len(out["valid_strategy_ids"]) > 1:
        assert out["winner"]["strategy_id"] not in out["dedupe"]["suppressed"]
        assert set(out["dedupe"]["suppressed"]) == set(out["valid_strategy_ids"]) - {
            out["winner"]["strategy_id"]
        }
    subs = build_strategy_submissions(symbol="BTC/USDT", evaluation=out)
    buy_subs = [s for s in subs if any(c.side == "buy" for c in s.contributions)]
    assert len(buy_subs) == 1
    assert buy_subs[0].strategy_id == out["winner"]["strategy_id"]


def test_disable_strategy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    save_strategies(default_catalog())
    set_strategy_enabled("strategy_d_bollinger_mean_reversion", False)
    cat = load_strategies()
    assert cat["strategies"]["strategy_d_bollinger_mean_reversion"]["enabled"] is False
    summary = catalog_summary(cat)
    assert summary["enabled_count"] == 3


@pytest.fixture()
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    return tmp_path


def test_admin_strategy_page_and_apis(env: Path) -> None:
    client = TestClient(app)
    r = client.get("/api/admin/strategy/", headers={"X-Admin-Password": "change-me"})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "10_strategy_management"
    assert len(body["strategies"]) == 4
    assert "single_winner_dedupe" in body["features"]

    r2 = client.get("/api/admin/strategy/catalog", headers={"X-Admin-Password": "change-me"})
    assert r2.status_code == 200
    assert r2.json()["count"] == 4

    sid = "strategy_a_ema_rsi_pullback"
    r3 = client.post(
        f"/api/admin/strategy/{sid}/enable",
        headers={"X-Admin-Password": "change-me"},
        json={"enabled": False},
    )
    assert r3.status_code == 200
    assert r3.json()["enabled"] is False

    r4 = client.post(
        f"/api/admin/strategy/{sid}",
        headers={"X-Admin-Password": "change-me"},
        json={"enabled": True, "min_signal_score": 80, "risk_reward": {"min_rr": 2.0}},
    )
    assert r4.status_code == 200
    st = r4.json()["strategy"]
    assert st["min_signal_score"] == 80
    assert st["risk_reward"]["min_rr"] == 2.0

    # HTML page includes strategy view
    home = client.get("/")
    assert home.status_code == 200
    assert "view-strategy" in home.text
    assert "Strategy Management" in home.text or "§10" in home.text
