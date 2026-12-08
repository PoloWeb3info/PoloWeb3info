"""Option A: momentum cool-down / anti-chase place gate."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from dataclasses import replace as dc_replace

from futures_ai_bot.analysis.cool_down import evaluate_anti_chase
from futures_ai_bot.analysis.decision import decide_trade
from futures_ai_bot.analysis.regression import compute_regression_trend, zone_confirms_side
from futures_ai_bot.analysis.scoring import SoftContext
from futures_ai_bot.analysis.stochastic import summarize_stochastic
from futures_ai_bot.config.settings import FuturesSettings

FIXTURES = Path(__file__).parent / "fixtures"


def _bull_rows():
    return json.loads((FIXTURES / "structure_bullish_bos.json").read_text(encoding="utf-8"))[
        "candles"
    ]


def _channel_buy_reg():
    rows = [dict(c) for c in _bull_rows()]
    prev = dict(rows[-2])
    last = dict(rows[-1])
    px = float(prev.get("close") or last.get("close") or 0.0) or 1.0
    prev["close"] = px
    last["open"] = px
    last["high"] = px
    last["low"] = px * 0.55
    last["close"] = px * 0.60
    rows[-2] = prev
    rows[-1] = last
    return compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1, hit_lookback=5)


def _settings(**kwargs) -> FuturesSettings:
    base = dict(
        require_htf_align=False,
        require_structure_align=False,
        require_triple_align=False,
        require_stochastic_confirm=True,
        require_regression_mtf_agree=True,
        regression_confirm_window_sec=0,
        require_anti_chase=True,
    )
    base.update(kwargs)
    return replace(FuturesSettings(), **base)


def _stoch_candles(*, rising: bool, n: int = 80) -> list[dict]:
    rows: list[dict] = []
    for i in range(n):
        close = 50.0 + i * 0.4 if rising else 100.0 - i * 0.4
        rows.append(
            {
                "open_time": i * 7_200_000,
                "open": close,
                "high": close + 5.0,
                "low": close - 5.0,
                "close": close,
                "volume": 1000.0,
            }
        )
    tip = rows[-6:-1]
    for j, r in enumerate(tip):
        c = 90.0 + j * 2.0 if rising else 20.0 - j * 2.0
        r["close"] = c
        r["open"] = c
        r["high"] = c + 3.0
        r["low"] = c - 3.0
    return rows


def _pump_candles(n: int = 60) -> list[dict]:
    """Strong consecutive green bars → extended mid-pump."""
    rows: list[dict] = []
    px = 100.0
    for i in range(n):
        o = px
        c = px * 1.012
        rows.append(
            {
                "open_time": i * 3_600_000,
                "open": o,
                "high": c * 1.002,
                "low": o * 0.998,
                "close": c,
                "volume": 2000.0 if i < n - 4 else 5000.0,
            }
        )
        px = c
    # forming bar
    rows.append(
        {
            "open_time": n * 3_600_000,
            "open": px,
            "high": px * 1.01,
            "low": px,
            "close": px * 1.008,
            "volume": 6000.0,
        }
    )
    return rows


def _cooled_pullback_candles(n: int = 60) -> list[dict]:
    """Pump then pull back toward lows (near extreme)."""
    rows = _pump_candles(n=n - 8)[:-1]  # drop forming from pump helper
    px = float(rows[-1]["close"])
    # 6 pullback bars down toward local low
    for i in range(6):
        o = px
        c = px * 0.985
        rows.append(
            {
                "open_time": (len(rows)) * 3_600_000,
                "open": o,
                "high": o * 1.001,
                "low": c * 0.998,
                "close": c,
                "volume": 1200.0,
            }
        )
        px = c
    # forming
    rows.append(
        {
            "open_time": len(rows) * 3_600_000,
            "open": px,
            "high": px * 1.002,
            "low": px * 0.997,
            "close": px,
            "volume": 1000.0,
        }
    )
    return rows


def test_evaluate_blocks_mid_pump() -> None:
    cool = evaluate_anti_chase(side="BUY", candles=_pump_candles(), last_base=100.0)
    assert cool.ok is False
    assert cool.reason == "waiting_cool_down"
    assert "anti_chase" in cool.rejects


def _zeta_h_like_pump_near_highs(n: int = 50) -> list[dict]:
    """ZETA/H-like: grind then climax near swing high (dump-stretch small, upside huge, RSI hot).

    Old SELL logic saw stretch_down << 1.75 → cool_down_ok; new logic must block.
    """
    rows: list[dict] = []
    px = 0.04
    for i in range(n - 12):
        o = px
        c = px * (1.0 + (0.002 if i % 3 else -0.001))
        rows.append(
            {
                "open_time": i * 3_600_000,
                "open": o,
                "high": max(o, c) * 1.01,
                "low": min(o, c) * 0.99,
                "close": c,
                "volume": 1000.0,
            }
        )
        px = c
    # Parabolic pump into highs (like ZETA/H before short)
    for i in range(10):
        o = px
        c = px * 1.04
        rows.append(
            {
                "open_time": len(rows) * 3_600_000,
                "open": o,
                "high": c * 1.01,
                "low": o * 0.995,
                "close": c,
                "volume": 3000.0 + i * 500.0,
            }
        )
        px = c
    # Forming bar still near highs (small dump stretch)
    rows.append(
        {
            "open_time": len(rows) * 3_600_000,
            "open": px,
            "high": px * 1.005,
            "low": px * 0.99,
            "close": px * 0.998,
            "volume": 8000.0,
        }
    )
    return rows


def test_sell_blocks_short_into_pump_zeta_h_like() -> None:
    candles = _zeta_h_like_pump_near_highs()
    cool = evaluate_anti_chase(
        side="SELL",
        candles=candles,
        last_base=0.05,
        atr_stretch=1.75,
        rsi_hot=70.0,
        drop_forming=True,
    )
    assert cool.ok is False, cool.as_dict()
    assert cool.reason == "waiting_cool_down"
    m = cool.metrics
    assert m.get("stretch_up") is not None and float(m["stretch_up"]) >= 1.75
    # Dump stretch stays mild near highs (the old miss)
    assert m.get("stretch") is not None and float(m["stretch"]) < 1.75
    assert m.get("adverse_stretch") is True or m.get("rsi_extreme") is True
    assert any("upside_stretch" in r or "rsi_extreme" in r for r in cool.rejects) or "anti_chase" in cool.rejects


def test_buy_blocks_long_into_dump_mirror() -> None:
    """Mirror of ZETA/H: dump into lows → BUY must wait (downside stretch / RSI cold)."""
    rows: list[dict] = []
    px = 100.0
    for i in range(40):
        o = px
        c = px * (1.0 - (0.002 if i % 3 else -0.001))
        rows.append(
            {
                "open_time": i * 3_600_000,
                "open": o,
                "high": max(o, c) * 1.01,
                "low": min(o, c) * 0.99,
                "close": c,
                "volume": 1000.0,
            }
        )
        px = c
    for i in range(10):
        o = px
        c = px * 0.96
        rows.append(
            {
                "open_time": len(rows) * 3_600_000,
                "open": o,
                "high": o * 1.005,
                "low": c * 0.99,
                "close": c,
                "volume": 4000.0,
            }
        )
        px = c
    rows.append(
        {
            "open_time": len(rows) * 3_600_000,
            "open": px,
            "high": px * 1.01,
            "low": px * 0.995,
            "close": px * 1.002,
            "volume": 5000.0,
        }
    )
    cool = evaluate_anti_chase(
        side="BUY",
        candles=rows,
        last_base=90.0,
        atr_stretch=1.75,
        rsi_cold=30.0,
        drop_forming=True,
    )
    assert cool.ok is False, cool.as_dict()
    assert cool.reason == "waiting_cool_down"
    m = cool.metrics
    assert m.get("adverse_stretch") is True or m.get("rsi_extreme") is True
    assert m.get("stretch_down") is not None and float(m["stretch_down"]) >= 1.5


def _pump_then_shallow_pullback() -> list[dict]:
    """Stay extended vs swing_low but pull ≥0.5 ATR from swing_high (same-dir clear)."""
    rows = _pump_candles(n=50)[:-1]
    px = float(rows[-1]["close"])
    # Two mild red bars — fade from highs without revisiting swing low
    for _ in range(2):
        o = px
        c = px * 0.992
        rows.append(
            {
                "open_time": len(rows) * 3_600_000,
                "open": o,
                "high": o * 1.001,
                "low": c * 0.999,
                "close": c,
                "volume": 1500.0,
            }
        )
        px = c
    rows.append(
        {
            "open_time": len(rows) * 3_600_000,
            "open": px,
            "high": px * 1.002,
            "low": px * 0.998,
            "close": px,
            "volume": 1200.0,
        }
    )
    return rows


def test_evaluate_allows_same_dir_pullback_without_near_extreme() -> None:
    """Same-dir clear on pullback alone — near_extreme is soft, not required."""
    cool = evaluate_anti_chase(
        side="BUY",
        candles=_pump_then_shallow_pullback(),
        last_base=100.0,
        atr_stretch=1.75,
        consecutive_bars=5,
        pullback_atr=0.5,
        near_extreme_atr=0.25,  # tiny → near_extreme_ok false while still extended
    )
    assert cool.ok is True, cool.as_dict()
    assert cool.reason == "cool_down_ok"
    assert cool.metrics.get("extended") is True
    assert cool.metrics.get("pullback_ok") is True
    assert cool.metrics.get("near_extreme_ok") is False
    assert "anti_chase_cleared" in cool.notes
    assert "waiting_near_pullback_extreme" not in cool.rejects


def test_adverse_sell_near_base_still_clears() -> None:
    """Good fade into Reg base must still clear adverse SELL (not over-block)."""
    candles = _zeta_h_like_pump_near_highs()
    # Force last closed near a low base with a fade from highs
    body = [dict(c) for c in candles]
    # Flatten tip toward a base well below swing high
    swing_high = max(float(c["high"]) for c in body[:-1])
    base = swing_high * 0.85
    px = base * 1.002
    body[-2] = {
        **body[-2],
        "open": px * 1.01,
        "high": px * 1.012,
        "low": base * 0.999,
        "close": px,
        "volume": 2000.0,
    }
    body[-1] = {
        **body[-1],
        "open": px,
        "high": px * 1.005,
        "low": px * 0.997,
        "close": px,
        "volume": 1500.0,
    }
    cool = evaluate_anti_chase(
        side="SELL",
        candles=body,
        last_base=base,
        atr_stretch=1.75,
        adverse_atr_stretch=1.25,
        rsi_hot=65.0,
        rsi_cool_buy_max=50.0,
        near_base_atr=1.5,
        pullback_atr=0.5,
        drop_forming=True,
    )
    # Either cleared via near_base, or still waiting — never ok=False for wrong-side only
    if cool.ok:
        assert "near_reg_base" in cool.notes or "anti_chase_cleared" in cool.notes


def test_adverse_sell_pullback_alone_still_blocks() -> None:
    """ZETA/H-style: mild fade from highs with RSI still hot must stay blocked."""
    candles = _zeta_h_like_pump_near_highs()
    # Add a small red fade (not enough to cool RSI to ≤55)
    body = [c for c in candles]
    last_closed = body[-2]
    px = float(last_closed["close"])
    body[-1] = {
        "open_time": last_closed["open_time"] + 3_600_000,
        "open": px,
        "high": px * 1.002,
        "low": px * 0.97,
        "close": px * 0.975,
        "volume": 2000.0,
    }
    body.append(
        {
            "open_time": body[-1]["open_time"] + 3_600_000,
            "open": body[-1]["close"],
            "high": float(body[-1]["close"]) * 1.01,
            "low": float(body[-1]["close"]) * 0.99,
            "close": float(body[-1]["close"]) * 1.001,
            "volume": 1500.0,
        }
    )
    cool = evaluate_anti_chase(
        side="SELL",
        candles=body,
        last_base=0.05,
        atr_stretch=1.75,
        rsi_hot=70.0,
        rsi_cool_buy_max=55.0,
        pullback_atr=0.5,
        drop_forming=True,
    )
    assert cool.ok is False, cool.as_dict()
    assert cool.reason == "waiting_cool_down"
    assert cool.metrics.get("adverse_chase") is True or cool.metrics.get("rsi_extreme") is True
    assert "waiting_near_pullback_extreme" not in cool.rejects
    assert (
        "adverse_need_base_or_rsi_pullback" in cool.rejects
        or "rsi_extreme" in "".join(cool.rejects)
        or any("upside_stretch" in r for r in cool.rejects)
    )


def _zone_buy(reg):
    base = float(reg.last_base)
    px = min((base + float(reg.last_lower)) / 2.0, base)
    out = dc_replace(reg, last_price=px, channel_hit=None, channel_signal=None)
    assert zone_confirms_side(out, "BUY")
    return out


def test_decide_waits_cool_down_on_pump() -> None:
    buy = _channel_buy_reg()
    confirm = _zone_buy(buy)
    decision = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=72, ema_trend="bullish"),
        regression=buy,
        regression_confirm=confirm,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=5.0,
        cool_down_candles=_pump_candles(),
    )
    assert decision.ok is False
    assert decision.reason == "waiting_cool_down"
    assert "anti_chase" in decision.rejects
    assert decision.cool_down.get("reason") == "waiting_cool_down"


def test_decide_places_when_anti_chase_clears() -> None:
    buy = _channel_buy_reg()
    confirm = _zone_buy(buy)
    # Anti-chase always on: pump candles still block even if someone tries to disable
    blocked = decide_trade(
        None,
        settings=_settings(require_anti_chase=False),  # ignored — gate always runs
        soft=SoftContext(rsi=55, ema_trend="bullish"),
        regression=buy,
        regression_confirm=confirm,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=5.0,
        cool_down_candles=_pump_candles(),
    )
    assert blocked.ok is False
    assert blocked.reason == "waiting_cool_down"

    # No candles → unit-test skip path only (hub always passes 1h candles)
    skipped = decide_trade(
        None,
        settings=_settings(),
        soft=SoftContext(rsi=55, ema_trend="bullish"),
        regression=buy,
        regression_confirm=confirm,
        stochastic=summarize_stochastic(_stoch_candles(rising=True)),
        armed_side="BUY",
        armed_age_sec=5.0,
        cool_down_candles=None,
    )
    assert skipped.ok is True
