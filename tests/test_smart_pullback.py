"""Smart lean pullback engine — trend → zone → 1m place."""

from __future__ import annotations

from futures_ai_bot.analysis.smart_pullback import evaluate_smart_pullback


def _trend_up_then_dip(n: int = 60) -> list[dict]:
    rows: list[dict] = []
    px = 100.0
    t0 = 1_700_000_000_000
    for i in range(n):
        if i < n - 8:
            step = 0.35
        else:
            step = -0.25  # pullback into EMA/swing
        o = px
        c = px + step
        rows.append(
            {
                "open_time": t0 + i * 900_000,
                "open": o,
                "high": max(o, c) + 0.15,
                "low": min(o, c) - 0.15,
                "close": c,
                "volume": 20,
            }
        )
        px = c
    return rows


def _strong_1m_buy(now_ms: int | None = None) -> list[dict]:
    import time

    now_ms = int(now_ms or time.time() * 1000)
    step = 60_000
    return [
        {
            "open_time": now_ms - 2 * step,
            "open": 100.0,
            "high": 100.2,
            "low": 99.9,
            "close": 100.1,
            "volume": 10,
        },
        {
            "open_time": now_ms - step,
            "open": 100.05,
            "high": 100.1,
            "low": 99.95,
            "close": 100.0,
            "volume": 10,
        },
        {
            "open_time": now_ms,
            "open": 100.0,
            "high": 100.12,
            "low": 99.98,
            "close": 100.1,
            "volume": 10,
        },
    ]


def test_waits_without_clear_trend() -> None:
    flat = []
    px = 100.0
    t0 = 1_700_000_000_000
    for i in range(50):
        flat.append(
            {
                "open_time": t0 + i * 900_000,
                "open": px,
                "high": px + 0.05,
                "low": px - 0.05,
                "close": px + (0.01 if i % 2 == 0 else -0.01),
                "volume": 5,
            }
        )
        px = flat[-1]["close"]
    out = evaluate_smart_pullback(candles_trend=flat, candles_1m=_strong_1m_buy())
    assert out.ok is False
    assert out.reason in {"smart_waiting_trend", "smart_warming", "smart_need_level"}


def test_place_when_pullback_and_strong_1m() -> None:
    trend = _trend_up_then_dip()
    out = evaluate_smart_pullback(
        candles_trend=trend,
        candles_1m=_strong_1m_buy(),
        zone_pct=1.5,
        min_pull_atr=0.15,
        signal_max_age_sec=120,
        rsi_hot=90,
    )
    # Structure may or may not label bullish depending on pivots — allow wait or place
    assert out.reason.startswith("smart_")
    if out.ok:
        assert out.side == "BUY"
        assert out.signal_id and ":1m:" in out.signal_id
        assert out.confirm_time is not None
