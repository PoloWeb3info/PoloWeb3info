"""1m confirm signal is live only for that candle minute (≤60s)."""

from __future__ import annotations

from futures_ai_bot.analysis.decision import decide_from_vbr
from futures_ai_bot.analysis.breakout_retest import VbrSnapshot
from futures_ai_bot.analysis.vbr_1m_entry import apply_1m_entry_gate
from futures_ai_bot.config.settings import FuturesSettings


def _vbr(confirm_time: int, *, ok: bool = True) -> dict:
    return {
        "ok": ok,
        "state": "ENTRY_SIGNAL",
        "side": "BUY",
        "reason": "vbr_1m_retouch",
        "rejects": [],
        "notes": ["signal_1m_ok"],
        "score": 88.0,
        "break_volume_ratio": 2.0,
        "break_time": confirm_time - 3600,
        "confirm_time": confirm_time,
        "level": {"price": 100.0, "structure_label": "HH"},
        "signal_id": f"BUY:vbr_break:{confirm_time - 3600}",
    }


def test_fresh_1m_confirm_is_place_ready() -> None:
    settings = FuturesSettings(signal_max_age_sec=60, vbr_require_choch=False)
    now = 1_700_000_030
    d = decide_from_vbr(_vbr(1_700_000_000), settings=settings, now_ts=now)
    assert d.ok is True
    assert "signal_1m_live" in d.soft_notes


def test_1m_confirm_expires_after_60s() -> None:
    settings = FuturesSettings(signal_max_age_sec=60, vbr_require_choch=False)
    now = 1_700_000_061
    d = decide_from_vbr(_vbr(1_700_000_000), settings=settings, now_ts=now)
    assert d.ok is False
    assert d.reason == "signal_1m_expired"
    assert "signal_stale" in d.rejects


def test_missing_confirm_time_rejected() -> None:
    settings = FuturesSettings(signal_max_age_sec=60, vbr_require_choch=False)
    v = _vbr(1_700_000_000)
    del v["confirm_time"]
    d = decide_from_vbr(v, settings=settings, now_ts=1_700_000_010)
    assert d.ok is False
    assert d.reason == "need_1m_confirm_time"


def test_apply_1m_gate_expires_stale_entry() -> None:
    snap = VbrSnapshot(
        ok=True,
        state="ENTRY_SIGNAL",
        side="BUY",
        reason="vbr_1m_retouch",
        notes=("signal_1m_ok",),
        score=88.0,
        break_time=1_700_000_000,
        confirm_time=1_699_999_000,  # >60s stale relative to "now" in gate
        zone_low=99.0,
        zone_high=101.0,
        level={"price": 100.0},
        markers=[],
    )
    # Gate uses wall clock — force expire via ancient confirm_time
    out = apply_1m_entry_gate(snap, [], enabled=True, signal_max_age_sec=60)
    assert out.ok is False
    assert out.reason == "signal_1m_expired"
