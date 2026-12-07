"""Phase 1–2 — Volume Breakout Top 100 foundation."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.strategy_management import (
    STRATEGY_PRIORITY,
    evaluate_strategy_c,
    load_strategies,
)
from spot_ta_bot.modules.trade_placement.position_sizing import (
    PositionSizingConfig,
    calculate_position_size,
)
from spot_ta_bot.modules.volume_breakout_top100 import (
    apply_upgrade_path_defaults,
    load_vbr_config,
)
from spot_ta_bot.modules.volume_breakout_top100.ranking import rank_top100_candidates
from spot_ta_bot.modules.volume_breakout_top100.rejects import evaluate_entry_rejects
from spot_ta_bot.modules.volume_breakout_top100.universe import select_top100_usdt_universe


@pytest.fixture()
def vbr_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("MARKET_SCANNER_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_MANAGEMENT_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("STRATEGY_CONTROLS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("VBR_TOP100_CONFIG_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.setenv("VBR_PAPER_FIRST", "1")
    monkeypatch.setenv("VBR_MAX_POSITION_USDT", "100")
    monkeypatch.setenv("VBR_MAX_POSITIONS", "2")
    return tmp_path


def test_strategy_priority_vbr_first() -> None:
    assert STRATEGY_PRIORITY[0] == "strategy_c_volume_breakout_retest"


def test_select_top100_by_quote_volume(vbr_env: Path) -> None:
    tickers = []
    for i in range(150):
        tickers.append(
            {
                "symbol": f"C{i:03d}USDT",
                "quote_volume": float(1_000_000 - i * 1000),
                "price_change_pct": 1.0,
                "last": 1.0,
            }
        )
    tickers.append({"symbol": "USDCUSDT", "quote_volume": 9e12, "price_change_pct": 0.0, "last": 1.0})
    out = select_top100_usdt_universe(tickers, limit=100, pin_defaults=False)
    assert out["ok"] is True
    assert out["universe_size"] == 100
    assert "USDCUSDT" not in out["watchlist"]
    assert out["watchlist"][0] == "C000USDT"
    assert out["rows"][0]["quote_volume_24h"] >= out["rows"][-1]["quote_volume_24h"]


def test_rejects_late_pump_and_no_volume(vbr_env: Path) -> None:
    r = evaluate_entry_rejects(
        volume_ratio=0.5,
        change_24h_pct=18.0,
        spread_bps=40.0,
        btc_change_24h_pct=-3.0,
        expected_net_usdt=0.01,
        round_trip_cost_usdt=0.05,
    )
    assert r["rejected"] is True
    assert "no_volume" in r["reasons"]
    assert "late_pump" in r["reasons"]
    assert "wide_spread" in r["reasons"]
    assert "weak_btc" in r["reasons"]
    assert "enp_lt_costs" in r["reasons"]


def test_rank_prefers_strong_non_pump(vbr_env: Path) -> None:
    rows = [
        {
            "symbol": "AAA/USDT",
            "symbol_raw": "AAAUSDT",
            "passed_filters": True,
            "tradable": True,
            "signal_score": 90,
            "quote_volume_24h": 80_000_000,
            "change_24h_pct": 3.0,
            "spread_bps": 5,
            "scan_tier": "deep",
            "market_trend": "up",
            "ema_trend": "bullish",
            "volume_ratio": 1.8,
        },
        {
            "symbol": "BBB/USDT",
            "symbol_raw": "BBBUSDT",
            "passed_filters": True,
            "tradable": True,
            "signal_score": 95,
            "quote_volume_24h": 90_000_000,
            "change_24h_pct": 25.0,  # late pump — excluded
            "spread_bps": 5,
            "scan_tier": "deep",
            "market_trend": "up",
            "ema_trend": "bullish",
            "volume_ratio": 2.0,
        },
    ]
    ranked = rank_top100_candidates(rows, min_score=50.0)
    assert len(ranked) == 1
    assert ranked[0]["symbol_raw"] == "AAAUSDT"
    assert ranked[0]["vbr_readiness_score"] >= 50


def test_position_cap_100_usdt(vbr_env: Path) -> None:
    cfg = PositionSizingConfig(
        risk_per_trade_pct=5.0,
        max_position_frac=1.0,
        max_position_usdt=100.0,
        stop_loss_pct=1.0,
        take_profit_pct=1.5,
    )
    res = calculate_position_size(
        equity_usdt=1000.0,
        available_usdt=1000.0,
        entry_price=100.0,
        stop_loss_price=99.0,
        estimated_exit_price=101.5,
        cfg=cfg,
    )
    assert res.ok is True
    assert res.position_size_usdt <= 100.0 + 1e-6


def test_activate_upgrade_path(vbr_env: Path) -> None:
    out = apply_upgrade_path_defaults(activate=True)
    assert out["ok"] is True
    assert out["activated"] is True
    cfg = load_vbr_config()
    assert cfg.max_position_usdt == 100.0
    assert cfg.max_simultaneous_positions == 2
    assert cfg.universe_size == 100
    cat = load_strategies()
    assert cat["strategies"]["strategy_c_volume_breakout_retest"]["enabled"] is True
    assert cat["strategies"]["strategy_a_ema_rsi_pullback"]["enabled"] is False
    assert cat["dedupe"]["priority"][0] == "strategy_c_volume_breakout_retest"
    assert out["controls"]["paper_trading_enabled"] is True


def test_strategy_c_requires_5m_and_volume(vbr_env: Path) -> None:
    analysis = AnalysisSnapshot(
        symbol="BTC/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": 101.0,
                "volume_ratio": 1.6,
                "volume_breakout": True,
                "atr": 1.0,
                "bullish_candle": True,
                "macd_hist": 0.2,
                "retest_support": True,
                "change_24h_pct": 2.0,
            },
        },
        regression={"ready": True, "classification": "bullish", "trend": "up", "channel_signals": {}},
    )
    market = MarketSnapshot(
        symbol="BTC/USDT",
        ready=True,
        market_structure={"trend": "uptrend", "bos": [{"direction": "bullish"}], "breakout_retest": {"retests": [{"code": "retest_resistance_as_support"}]}},
        support_resistance={"resistance": [100.0], "support": [95.0]},
        volume={"ratio": 1.6},
        order_book={"spread_bps": 4.0, "depth_quote": 100_000},
    )
    mtf = {
        "direction": {"bias": "bullish"},
        "confirmation": {"bias": "bullish"},
        "execution": {"bias": "bullish"},
        "entry": {"bias": "bullish"},
    }
    cfg = load_strategies()["strategies"]["strategy_c_volume_breakout_retest"]
    cfg["_equity_usdt"] = 200.0
    ev = evaluate_strategy_c(analysis=analysis, market=market, mtf=mtf, cfg=cfg)
    assert ev.valid is True
    ids = {c.id for c in ev.conditions}
    assert "five_m_bullish_confirm" in ids
    assert "spread_and_enp_ok" in ids


def test_admin_vbr_endpoints(vbr_env: Path) -> None:
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me"}
    g = client.get("/api/admin/volume-breakout-top100/", headers=headers)
    assert g.status_code == 200
    body = g.json()
    assert body["ok"] is True
    assert body["primary_strategy"] == "strategy_c_volume_breakout_retest"
    assert body["paper_first"] is True
    act = client.post("/api/admin/volume-breakout-top100/activate", headers=headers)
    assert act.status_code == 200
    assert act.json()["activated"] is True
