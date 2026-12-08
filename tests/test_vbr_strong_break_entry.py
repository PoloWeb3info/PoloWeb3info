"""Strong-break entry: volume break places without retest (tight SL)."""

from __future__ import annotations

from futures_ai_bot.analysis.breakout_retest import compute_breakout_retest
from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.config.settings import FuturesSettings


def _c(i: int, o: float, h: float, l: float, c: float, v: float = 100.0) -> dict:
    return {
        "open_time": 1_700_000_000_000 + i * 3_600_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": v,
    }


def _break_up_no_retest() -> list[dict]:
    rows: list[dict] = []
    for i in range(40):
        rows.append(_c(i, 95, 96, 94.5, 95.2, v=100))
    # Resistance pivot ~100
    piv = 28
    rows[piv] = _c(piv, 98, 100, 97.5, 98.5, v=100)
    for j in range(piv - 5, piv):
        rows[j] = _c(j, 96, 97.5, 95.5, 96.5, v=100)
    for j in range(piv + 1, piv + 6):
        rows[j] = _c(j, 96, 97.5, 95.5, 96.5, v=100)
    # Volume break up, no retest yet — forming continues up
    rows.append(_c(40, 98, 102, 97.8, 101.5, v=350))
    rows.append(_c(41, 101.5, 102.2, 101.2, 101.8, v=120))  # forming / next
    return rows


def test_strong_break_entry_without_retest() -> None:
    rows = _break_up_no_retest()
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=True,
        break_entry_max_age_bars=2,
        break_sl_atr=0.25,
    )
    assert snap.ok is True
    assert snap.reason == "vbr_strong_break"
    assert snap.side == "BUY"
    assert snap.sl is not None and snap.tp is not None
    assert snap.sl < float(rows[-1]["close"])
    assert any(m.get("text") == "ENTRY" for m in snap.markers)
    assert "no_retest" in snap.notes


def test_break_entry_disabled_waits_retest() -> None:
    rows = _break_up_no_retest()
    snap = compute_breakout_retest(
        rows,
        require_htf=False,
        pivot_n=5,
        min_swing_atr=0.0,
        level_mode="latest",
        vol_mult=1.5,
        allow_break_entry=False,
    )
    assert snap.ok is False
    assert snap.reason == "vbr_waiting_retest"


def test_decide_strong_break_needs_choch() -> None:
    settings = FuturesSettings(vbr_require_choch=True, min_signal_score=80)
    vbr = {
        "ok": True,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_strong_break",
        "rejects": [],
        "notes": ["break_ok", "strong_break_entry", "no_retest"],
        "score": 88.0,
        "break_volume_ratio": 2.1,
        "break_time": 1_700_000_000,
    }
    rejected = decide_from_vbr(vbr, settings=settings, choch_overlay={"events": []}, now_ts=1_700_001_000)
    assert rejected.ok is False
    overlay = {
        "events": [
            {"event_type": "CHoCH", "direction": "bullish", "level": 99.0, "open_time": 1_699_999_000}
        ]
    }
    ok = decide_from_vbr(vbr, settings=settings, choch_overlay=overlay, now_ts=1_700_001_000)
    assert ok.ok is True
    assert ok.reason == "vbr_strong_break_choch"
