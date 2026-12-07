"""VBR: don't miss volume pumps — C-only winners + smarter §9.1 scoring."""

from __future__ import annotations

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.signals.scoring import score_signal
from spot_ta_bot.modules.strategy_management import evaluate_all_strategies, evaluate_strategy_c


def _analysis(*, vol: float = 2.7, rsi: float = 55.0, close: float = 0.041) -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="MINA/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": close,
                "ema_trend": "bullish",
                "ema_crossover_bullish": True,
                "ema_pullback_near_20": True,
                "rsi": rsi,
                "macd_hist": 0.02,
                "volume_ratio": vol,
                "volume_breakout": vol >= 1.5,
                "atr": 0.0008,
                "bullish_candle": True,
            },
        },
        regression={
            "ready": True,
            "classification": "bullish",
            "trend": "up",
            "near_upper": False,
            "channel_signals": {"buy_candidates": [], "active_codes": []},
        },
    )


def _market() -> MarketSnapshot:
    return MarketSnapshot(
        symbol="MINA/USDT",
        ready=True,
        structure={"trend": "range"},
        market_structure={
            "trend": "range",
            "breakout_retest": {
                "breakouts": [{"code": "breakout_resistance", "direction": "up"}],
                "retests": [],
            },
        },
        support_resistance={"resistance": 0.039, "support": 0.036},
        volume={"ratio": 2.7, "change_24h_pct": 8.9},
        order_book={"spread_bps": 3.0, "depth_quote": 90_000, "mid": 0.041},
        ticker={"price_change_pct": 8.9},
    )


def _mtf(*, h1: str = "neutral") -> dict:
    return {
        "ready": True,
        "direction": {"bias": h1, "strength": "moderate"},
        "confirmation": {"bias": "bullish", "strength": "strong"},
        "execution": {"bias": "bullish"},
        "confluence": {},
    }


def test_vbr_pump_score_clears_eighty(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRICT_STRATEGY", "1")
    scored = score_signal(
        analysis=_analysis(),
        market=_market(),
        mtf=_mtf(h1="bullish"),
        side="buy",
    )
    assert float(scored["score"]) >= 80.0
    keys = {c["key"]: c for c in scored["components"]}
    assert keys["volume_confirmation"]["points"] >= 10
    assert keys["regression_channel_setup"]["points"] >= 5
    assert keys["rsi_confirmation"]["points"] > 0


def test_strategy_d_cannot_win_when_vbr_strict(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRICT_STRATEGY", "1")
    monkeypatch.setenv("LIVE_SOFT_STRATEGY", "0")
    catalog = {
        "strategies": {
            "strategy_a_ema_rsi_pullback": {"enabled": True, "indicator_parameters": {}, "risk_reward": {}},
            "strategy_b_regression_channel_reclaim": {
                "enabled": True,
                "indicator_parameters": {},
                "risk_reward": {},
            },
            "strategy_c_volume_breakout_retest": {
                "enabled": True,
                "indicator_parameters": {
                    "min_volume_ratio": 0.0,
                    "max_entry_change_24h_pct": 12.0,
                    "max_chase_change_24h_pct": 22.0,
                    "max_extension_atr": 3.0,
                },
                "risk_reward": {"stop_loss_pct": 1.0, "take_profit_pct": 1.5, "tp1_rr": 1.5},
                "_equity_usdt": 300,
            },
            "strategy_d_bollinger_mean_reversion": {
                "enabled": True,
                "indicator_parameters": {"rsi_recover_above": 35, "adx_opposing_threshold": 25},
                "risk_reward": {"stop_loss_pct": 1.0, "take_profit_pct": 1.5},
            },
        }
    }
    # Make D look "valid" via BB reclaim-ish values, C via break-and-hold.
    analysis = _analysis()
    analysis.indicators["values"]["bb_lower"] = 0.038
    analysis.indicators["values"]["bb_mid"] = 0.040
    analysis.indicators["values"]["bb_lower_reclaim"] = True
    analysis.indicators["values"]["adx"] = 18
    analysis.indicators["values"]["plus_di"] = 20
    analysis.indicators["values"]["minus_di"] = 10
    out = evaluate_all_strategies(
        analysis=analysis,
        market=_market(),
        mtf=_mtf(h1="bullish"),
        catalog=catalog,
        equity_usdt=300,
    )
    winner = out.get("winner") or {}
    assert winner.get("strategy_id") == "strategy_c_volume_breakout_retest"
    assert out.get("vbr_strict") is True


def test_strategy_c_break_and_hold_on_volume_pump(monkeypatch) -> None:
    monkeypatch.setenv("VBR_STRICT_STRATEGY", "1")
    cfg = {
        "enabled": True,
        "indicator_parameters": {
            "min_volume_ratio": 0.0,
            "max_entry_change_24h_pct": 12.0,
            "max_chase_change_24h_pct": 22.0,
            "max_extension_atr": 3.0,
            "max_spread_bps": 50.0,
        },
        "risk_reward": {"stop_loss_pct": 1.0, "tp1_rr": 1.5, "take_profit_pct": 1.5},
        "_equity_usdt": 300,
    }
    ev = evaluate_strategy_c(
        analysis=_analysis(vol=2.7, rsi=55),
        market=_market(),
        mtf=_mtf(h1="bullish"),
        cfg=cfg,
    )
    assert ev.valid is True
    retest = next(c for c in ev.conditions if c.id == "retest_confirms_support")
    assert retest.passed is True
    assert "break_and_hold" in (retest.detail or "")
