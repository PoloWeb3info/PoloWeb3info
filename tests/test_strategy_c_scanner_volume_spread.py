"""Strategy C: scanner volume inject, break-and-hold, spread align ~50bps."""

from __future__ import annotations

from spot_ta_bot.modules.analysis.engine import AnalysisSnapshot
from spot_ta_bot.modules.market.engine import MarketSnapshot
from spot_ta_bot.modules.strategy_management import evaluate_strategy_c


def _analysis(*, candle_vol: float = 0.59) -> AnalysisSnapshot:
    return AnalysisSnapshot(
        symbol="TOWNS/USDT",
        ready=True,
        indicators={
            "ready": True,
            "values": {
                "close": 0.012,
                "ema_trend": "bullish",
                "rsi": 55.0,
                "macd_hist": 0.01,
                "volume_ratio": candle_vol,
                "volume_breakout": False,
                "atr": 0.0004,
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


def _market(*, spread: float = 46.9) -> MarketSnapshot:
    return MarketSnapshot(
        symbol="TOWNS/USDT",
        ready=True,
        structure={"trend": "uptrend"},
        market_structure={
            "breakout_retest": {
                "breakouts": [{"code": "breakout_resistance", "direction": "up"}],
                "retests": [],
            }
        },
        support_resistance={"resistance": 0.011, "support": 0.010},
        volume={"ratio": 0.59, "change_24h_pct": 11.1},
        order_book={"spread_bps": spread, "depth_quote": 50_000, "mid": 0.012},
        ticker={"price_change_pct": 11.1},
    )


def _mtf() -> dict:
    return {
        "ready": True,
        "direction": {"bias": "bullish", "strength": "moderate"},
        "confirmation": {"bias": "bullish", "strength": "strong"},
        "execution": {"bias": "bullish"},
    }


def _cfg() -> dict:
    return {
        "enabled": True,
        "indicator_parameters": {
            "min_volume_ratio": 0.0,
            "max_entry_change_24h_pct": 12.0,
            "max_chase_change_24h_pct": 22.0,
            "max_extension_atr": 2.5,
            "max_spread_bps": 50.0,
        },
        "risk_reward": {"stop_loss_pct": 1.0, "tp1_rr": 1.5, "take_profit_pct": 1.5},
        "_equity_usdt": 300,
    }


def test_strategy_c_uses_scanner_volume_not_candle(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("VBR_STRICT_STRATEGY", "1")
    monkeypatch.setenv("MAX_SPREAD_BPS", "50")
    # Fake scanner results with surge volume for TOWNS.
    import json
    from pathlib import Path

    results = {
        "rows": [
            {
                "symbol_raw": "TOWNSUSDT",
                "symbol": "TOWNS/USDT",
                "volume_ratio": 1.56,
                "volume_breakout": True,
                "change_24h_pct": 11.1,
                "signal_score": 82.0,
                "scan_tier": "deep",
                "passed_filters": True,
                "tradable": True,
            }
        ]
    }
    # market_scanner load_results reads beside STATUS_PATH
    (tmp_path / "market_scanner_results.json").write_text(json.dumps(results), encoding="utf-8")

    # Point MARKET_SCANNER_PATH / STATUS so load_results finds our file
    monkeypatch.setenv("MARKET_SCANNER_PATH", str(tmp_path / "status.json"))

    ev = evaluate_strategy_c(
        analysis=_analysis(candle_vol=0.59),
        market=_market(spread=46.9),
        mtf=_mtf(),
        cfg=_cfg(),
    )
    vol = next(c for c in ev.conditions if c.id == "volume_exceeds_average")
    assert vol.passed is True
    assert "source=scanner" in (vol.detail or "")
    assert "1.56" in (vol.detail or "")

    retest = next(c for c in ev.conditions if c.id == "retest_confirms_support")
    assert retest.passed is True
    assert "break_and_hold" in (retest.detail or "")

    spread = next(c for c in ev.conditions if c.id == "spread_and_enp_ok")
    assert spread.passed is True
    assert ev.valid is True


def test_strategy_c_rejects_absurd_spread(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("MARKET_SCANNER_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("VBR_ABSURD_SPREAD_BPS", "100")
    import json

    (tmp_path / "market_scanner_results.json").write_text(
        json.dumps(
            {
                "rows": [
                    {
                        "symbol_raw": "TOWNSUSDT",
                        "volume_ratio": 2.0,
                        "volume_breakout": True,
                        "change_24h_pct": 8.0,
                        "passed_filters": True,
                        "tradable": True,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    ev = evaluate_strategy_c(
        analysis=_analysis(candle_vol=2.0),
        market=_market(spread=120.0),
        mtf=_mtf(),
        cfg=_cfg(),
    )
    spread = next(c for c in ev.conditions if c.id == "spread_and_enp_ok")
    assert spread.passed is False
    assert ev.valid is False
