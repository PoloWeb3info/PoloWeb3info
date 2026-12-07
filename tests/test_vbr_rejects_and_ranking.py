"""VBR Top100 rejects + readiness ranking — volume pumps vs chase junk."""

from __future__ import annotations

from spot_ta_bot.modules.volume_breakout_top100.ranking import rank_top100_candidates, score_breakout_readiness
from spot_ta_bot.modules.volume_breakout_top100.rejects import evaluate_entry_rejects


def test_rejects_absolute_chase() -> None:
    out = evaluate_entry_rejects(
        volume_ratio=3.0,
        change_24h_pct=28.0,
        spread_bps=5.0,
        retest_ok=True,
        extension_atr=1.0,
    )
    assert out["rejected"] is True
    assert "late_pump" in out["reasons"]
    assert out["details"].get("late_pump_kind") == "absolute_chase"


def test_rejects_soft_cap_without_volume_structure(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRATEGY_C_OPTIONAL", "0")
    out = evaluate_entry_rejects(
        volume_ratio=1.2,
        change_24h_pct=15.0,
        spread_bps=5.0,
        retest_ok=False,
        extension_atr=1.0,
    )
    assert out["rejected"] is True
    assert "late_pump" in out["reasons"]


def test_soft_cap_allowed_when_c_structure_optional(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRATEGY_C_OPTIONAL", "1")
    out = evaluate_entry_rejects(
        volume_ratio=1.2,
        change_24h_pct=15.0,
        spread_bps=5.0,
        retest_ok=False,
        extension_atr=8.0,
    )
    assert out["rejected"] is False
    assert out["details"].get("structure_optional") is True


def test_allows_structured_early_pump_above_soft_cap() -> None:
    out = evaluate_entry_rejects(
        volume_ratio=2.2,
        change_24h_pct=16.0,
        spread_bps=5.0,
        retest_ok=True,
        extension_atr=1.2,
        btc_change_24h_pct=0.5,
    )
    assert out["rejected"] is False
    assert out["details"].get("structured_pump") is True


def test_no_volume_gate_disabled_by_default() -> None:
    """Hard ≥1.5× volume reject is off (min_volume_ratio default 0)."""
    out = evaluate_entry_rejects(
        volume_ratio=0.8,
        change_24h_pct=4.0,
        spread_bps=5.0,
        retest_ok=True,
        quote_volume_24h=5_000_000,
    )
    assert "no_volume" not in out["reasons"]


def test_rejects_low_quote_volume_under_1m(monkeypatch) -> None:
    monkeypatch.setenv("VBR_MIN_QUOTE_VOLUME_24H", "1000000")
    out = evaluate_entry_rejects(
        volume_ratio=2.0,
        change_24h_pct=5.0,
        spread_bps=5.0,
        retest_ok=True,
        quote_volume_24h=250_000,
    )
    assert out["rejected"] is True
    assert "low_quote_volume" in out["reasons"]


def test_allows_quote_volume_at_or_above_1m(monkeypatch) -> None:
    monkeypatch.setenv("VBR_MIN_QUOTE_VOLUME_24H", "1000000")
    out = evaluate_entry_rejects(
        volume_ratio=1.2,
        change_24h_pct=5.0,
        spread_bps=5.0,
        retest_ok=True,
        quote_volume_24h=1_000_000,
        btc_change_24h_pct=0.5,
    )
    assert "low_quote_volume" not in out["reasons"]
    assert out["rejected"] is False


def test_rejects_weak_btc() -> None:
    out = evaluate_entry_rejects(
        volume_ratio=2.0,
        change_24h_pct=5.0,
        spread_bps=5.0,
        btc_change_24h_pct=-3.5,
        retest_ok=True,
    )
    assert out["rejected"] is True
    assert "weak_btc" in out["reasons"]


def test_readiness_prefers_volume_surge() -> None:
    pump = score_breakout_readiness(
        {
            "signal_score": 82,
            "quote_volume_24h": 2e7,
            "volume_ratio": 2.8,
            "volume_breakout": True,
            "change_24h_pct": 8.0,
            "market_trend": "bullish",
            "ema_trend": "bullish",
        }
    )
    grind = score_breakout_readiness(
        {
            "signal_score": 92,
            "quote_volume_24h": 2e7,
            "volume_ratio": 0.7,
            "volume_breakout": False,
            "change_24h_pct": 1.0,
            "market_trend": "bullish",
            "ema_trend": "bullish",
        }
    )
    assert pump > grind
    assert pump >= 80


def test_readiness_prefers_doge_uni_style_setup() -> None:
    """Manual profitable picks: dual TF bull + RSI sweet zone + liquid."""
    doge_like = score_breakout_readiness(
        {
            "signal_score": 80,
            "quote_volume_24h": 45e6,
            "volume_ratio": 1.9,
            "change_24h_pct": 9.5,
            "market_trend": "bullish",
            "ema_trend": "bullish",
            "m15_bias": "bullish",
            "m30_bias": "bullish",
            "rsi": 60.0,
        }
    )
    hot_rsi = score_breakout_readiness(
        {
            "signal_score": 80,
            "quote_volume_24h": 45e6,
            "volume_ratio": 1.9,
            "change_24h_pct": 9.5,
            "market_trend": "bullish",
            "ema_trend": "bullish",
            "m15_bias": "bullish",
            "m30_bias": "bullish",
            "rsi": 82.0,
        }
    )
    assert doge_like > hot_rsi


def test_rank_excludes_under_1m_quote_volume(monkeypatch) -> None:
    monkeypatch.setenv("VBR_MIN_QUOTE_VOLUME_24H", "1000000")
    ranked = rank_top100_candidates(
        [
            {
                "symbol_raw": "THINUSDT",
                "signal_score": 90,
                "passed_filters": True,
                "tradable": True,
                "scan_tier": "deep",
                "change_24h_pct": 8.0,
                "quote_volume_24h": 400_000,
                "volume_ratio": 2.0,
                "market_trend": "bullish",
            },
            {
                "symbol_raw": "FATUSDT",
                "signal_score": 84,
                "passed_filters": True,
                "tradable": True,
                "scan_tier": "deep",
                "change_24h_pct": 8.0,
                "quote_volume_24h": 12_000_000,
                "volume_ratio": 1.8,
                "market_trend": "bullish",
                "m15_bias": "bullish",
                "m30_bias": "bullish",
                "rsi": 55,
            },
        ]
    )
    syms = {r["symbol_raw"] for r in ranked}
    assert "THINUSDT" not in syms
    assert "FATUSDT" in syms


def test_rank_excludes_chase_keeps_volume_pump() -> None:
    ranked = rank_top100_candidates(
        [
            {
                "symbol_raw": "CHASEUSDT",
                "signal_score": 95,
                "passed_filters": True,
                "tradable": True,
                "scan_tier": "deep",
                "change_24h_pct": 40.0,
                "quote_volume_24h": 5e7,
                "volume_ratio": 4.0,
                "volume_breakout": True,
                "market_trend": "bullish",
            },
            {
                "symbol_raw": "REALUSDT",
                "signal_score": 84,
                "passed_filters": True,
                "tradable": True,
                "scan_tier": "deep",
                "change_24h_pct": 11.0,
                "quote_volume_24h": 3e7,
                "volume_ratio": 2.4,
                "volume_breakout": True,
                "market_trend": "bullish",
                "ema_trend": "bullish",
            },
            {
                "symbol_raw": "JUNKUSDT",
                "signal_score": 90,
                "passed_filters": True,
                "tradable": True,
                "scan_tier": "deep",
                "change_24h_pct": 2.0,
                "quote_volume_24h": 3e7,
                "volume_ratio": 0.6,
                "volume_breakout": False,
                "market_trend": "bullish",
            },
        ],
        min_score=80,
        require_deep=True,
    )
    syms = [r["symbol_raw"] for r in ranked]
    assert "CHASEUSDT" not in syms
    assert "REALUSDT" in syms
    assert ranked[0]["symbol_raw"] == "REALUSDT"
