"""Hard one-place is per 1m confirm id — not the whole 1h break."""

from __future__ import annotations

from futures_ai_bot.analysis.consumed_signals import hard_blocked_ids, record_consumed
from futures_ai_bot.analysis.breakout_retest import VbrSnapshot
from futures_ai_bot.analysis.vbr_1m_entry import apply_1m_entry_gate


def _bar(mins_ago: int, o: float, h: float, l: float, c: float) -> dict:
    import time

    now_ms = int(time.time() * 1000)
    return {
        "open_time": now_ms - mins_ago * 60_000,
        "open": o,
        "high": h,
        "low": l,
        "close": c,
        "volume": 10.0,
    }


def test_1m_confirm_gets_unique_place_signal_id() -> None:
    import time

    break_t = int(time.time()) - 3600
    snap = VbrSnapshot(
        ok=False,
        state="BREAK_WATCH",
        side="BUY",
        reason="vbr_waiting_retest",
        notes=("break_ok",),
        break_time=break_t,
        break_volume_ratio=2.0,
        atr=1.0,
        zone_low=99.95,
        zone_high=100.05,
        level={"price": 100.0, "time": break_t - 100},
        signal_id=f"BUY:vbr_break:{break_t}",
        markers=[],
    )
    candles = [
        _bar(1, 100.1, 100.15, 99.97, 100.0),
        _bar(0, 100.0, 100.06, 99.98, 100.04),
    ]
    out = apply_1m_entry_gate(
        snap,
        candles,
        candles_retouch=candles,
        enabled=True,
        signal_max_age_sec=60,
    )
    assert out.ok is True
    assert out.confirm_time is not None
    assert out.signal_id == f"BUY:vbr_break:{break_t}:1m:{int(out.confirm_time)}"
    assert ":1m:" in (out.signal_id or "")


def test_prior_break_consume_does_not_block_new_1m_id() -> None:
    break_t = 1_700_000_000
    confirm_t = 1_700_001_200
    old_id = f"BUY:vbr_break:{break_t}"
    new_id = f"BUY:vbr_break:{break_t}:1m:{confirm_t}"
    consumed = record_consumed({}, symbol="ADAUSDT", signal_id=old_id, placed_at=1_700_000_500)
    blocked = hard_blocked_ids(consumed, symbol="ADAUSDT", now=1_700_001_210, hard_one_place=True)
    assert old_id in blocked
    assert new_id not in blocked
