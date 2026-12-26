"""4h live rules and parity with the tested reference breakout."""

import importlib.util
import subprocess
import sys
from pathlib import Path

from trend_bot.four_hour import (
    breakout,
    cancel_reason,
    chart_read,
    entry_ready,
    liquid,
    prior_quote_volume,
    size_quantity,
)
from trend_bot.live import LiveBook

H = 14400
T = 1_783_440_000  # aligned later by construction below
# Use a known aligned UTC stamp: 2026-07-07 16:00 UTC = 1783439999? compute in test.
REF = Path("/cursor/stores/bc-08209f4a-e4a7-4383-87d0-87c1eba50e85/internal/selective-futures/four-hour/strategy.bundle")


def aligned_now():
    stamp = 1_783_468_800
    assert stamp % H == 0
    return stamp


def bars_for(direction=1, now=None):
    now = now or aligned_now()
    mother_t = now - 3 * H
    inside_t = now - 2 * H
    bar_t = now - H
    if direction == 1:
        mother = {"time": mother_t, "open": 98, "high": 100, "low": 97, "close": 99}
        inside = {"time": inside_t, "open": 98.5, "high": 99.5, "low": 97.5, "close": 99}
        bar = {"time": bar_t, "open": 99, "high": 100.4, "low": 98.8, "close": 100.2}
    else:
        mother = {"time": mother_t, "open": 102, "high": 103, "low": 100, "close": 101}
        inside = {"time": inside_t, "open": 101.5, "high": 102.5, "low": 100.5, "close": 101}
        bar = {"time": bar_t, "open": 101, "high": 101.2, "low": 99.6, "close": 99.8}
    forming = {"time": now, "open": bar["close"], "high": bar["close"], "low": bar["close"], "close": bar["close"]}
    return [mother, inside, bar, forming]


def minutes(now, quote=20000):
    rows = []
    start = now - 1440 * 60
    for i in range(1440):
        stamp = start + i * 60
        rows.append({"time": stamp, "open": 100, "high": 100, "low": 100, "close": 100, "quote_volume": quote})
    rows.append({"time": now, "open": 100, "high": 100, "low": 100, "close": 100, "quote_volume": 1})
    return rows


def test_both_sides_and_forming_bar_ignored():
    now = aligned_now()
    long = breakout("BTCUSDT", bars_for(1, now), now)
    short = breakout("BTCUSDT", bars_for(-1, now), now)
    assert long and long.side == "LONG" and long.level == 100
    assert short and short.side == "SHORT" and short.level == 100
    assert abs(long.stop - (100 - 0.95)) < 1e-9
    assert abs(short.stop - (100 + 0.95)) < 1e-9
    # A forming candle after confirmation is not one of the three closed bars.
    later = bars_for(1, now)
    assert breakout("BTCUSDT", later, now + 60).side == "LONG"


def test_volume_uses_prior_closed_minutes_only():
    now = aligned_now()
    rows = minutes(now, quote=13889)
    assert prior_quote_volume(rows, now) >= 20_000_000
    assert liquid(rows, now)
    thin = minutes(now, quote=1000)
    assert not liquid(thin, now)
    # The forming minute is not part of the prior day.
    rows[-1]["quote_volume"] = 50_000_000
    assert prior_quote_volume(rows, now) == prior_quote_volume(rows[:-1], now)


def test_retest_window_and_cancel_rules():
    now = aligned_now()
    plan = breakout("BTCUSDT", bars_for(1, now), now)
    assert not entry_ready(plan, 100.1, now + 30)
    assert entry_ready(plan, 100.1, now + 60)
    assert not entry_ready(plan, 100.1, now + 1800)
    assert not entry_ready(plan, 100.3, now + 60)
    assert cancel_reason(plan, 99.9, [], now + 120, True) == "breached"
    assert cancel_reason(plan, plan.take, [], now + 120, True) == "target_passed"
    assert cancel_reason(plan, 100.1, [], plan.expires, True) == "expired"
    assert cancel_reason(plan, 100.1, [], now + 120, False) == "volume"
    wick = [{"time": now + 60, "open": 100.1, "high": 100.1, "low": 99.9, "close": 100.1}]
    assert cancel_reason(plan, 100.1, wick, now + 120, True) == "breached"


def test_hard_notional_skips_minimum_above_cap():
    qty = size_quantity(100.2, 0.001, 0.001, 5)
    assert qty > 0 and qty * 100.2 <= 30
    assert size_quantity(100.2, 1, 1, 5) == 0
    assert size_quantity(10, 1, 1, 31) == 0


def test_daily_cap_counts_unfilled_and_survives_restart(tmp_path):
    path = tmp_path / "live.json"
    book = LiveBook(path)
    assert book.record_issue("2026-12-26", "a")
    assert book.record_issue("2026-12-26", "b")
    assert not book.record_issue("2026-12-26", "c")
    again = LiveBook(path)
    assert again.issued_today("2026-12-26") == 2
    assert again.setup_issued("a")
    assert not again.record_issue("2026-12-26", "d")


def test_restart_catch_up_does_not_issue_a_plan_confirmed_before_start(tmp_path, monkeypatch):
    from trend_bot.engine import Engine
    from trend_bot.four_hour import dhaka_day

    confirmed = aligned_now()
    plan = breakout("BTCUSDT", bars_for(1, confirmed), confirmed + 90)
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: confirmed + 90)
    engine = Engine.__new__(Engine)
    engine.book = LiveBook(tmp_path / "live.json")
    engine.started_at = confirmed + 30
    row = {"symbol": "BTCUSDT", "plan": plan, "quote_volume": 30_000_000, "stale": False}
    engine._issue_four_hour([row])
    assert engine.book.pending_setups() == {}
    assert engine.book.issued_today(dhaka_day(confirmed + 90)) == 0

    engine.started_at = confirmed - 5
    engine._issue_four_hour([row])
    assert "BTCUSDT" in engine.book.pending_setups()
    assert engine.book.issued_today(dhaka_day(confirmed + 90)) == 1


def test_adopt_keeps_existing_protections_and_does_not_cancel(tmp_path):
    book = LiveBook(tmp_path / "live.json")

    class Client:
        def __init__(self):
            self.cancelled = False
            self.placed = []

        def positions(self):
            return [{"symbol": "ARBUSDT", "positionAmt": "-10", "entryPrice": "0.4", "markPrice": "0.4"}]

        def filters(self, symbol):
            return {"tick": "0.0001", "step": "0.1", "min_qty": "0.1", "min_notional": "5"}

        def algo_orders(self, symbol):
            return [
                {"orderType": "STOP_MARKET", "triggerPrice": "0.42"},
                {"orderType": "TAKE_PROFIT_MARKET", "triggerPrice": "0.36"},
            ]

        def cancel_all(self, symbol):
            self.cancelled = True

        def close_protect(self, *args):
            self.placed.append(args)

    book.client = Client()
    book.adopt_missing([{"symbol": "ARBUSDT", "side": "SHORT", "stop": 0.5, "take": 0.3}])
    assert book.client.cancelled is False
    assert book.client.placed == []
    opened = book.snapshot()["open"][0]
    assert opened["stop"] == 0.42
    assert opened["take"] == 0.36


def test_rule_change_drops_old_pending_and_marks_open_legacy(tmp_path):
    path = tmp_path / "live.json"
    path.write_text(
        '{"signal_rule":"chart_structure","pending_setups":{"BTCUSDT":{"symbol":"BTCUSDT","side":"LONG"}},'
        '"open":[{"symbol":"ETHUSDT","side":"SHORT","stop":1,"take":2}]}'
    )
    book = LiveBook(path)
    assert book.pending_setups() == {}
    assert book.state["open"][0]["stop"] == 1
    assert book.state["open"][0]["take"] == 2
    assert "legacy" not in book.state["open"][0]
    assert book.state["signal_rule"] == "four_hour_inside"


def _reference_breakout():
    if not REF.exists():
        return None
    dest = Path("/tmp/selective-ref-test")
    dest.mkdir(exist_ok=True)
    subprocess.run(
        ["git", "clone", "-q", str(REF), str(dest / "repo")],
        check=False,
    )
    # Bundle needs the base commit, so read the file from the fetched ref instead.
    raw = subprocess.check_output(
        ["git", "-C", "/agent/repos/PoloWeb3info", "show", "refs/tmp/selective-4h:selective/signals.py"],
        text=True,
    )
    data = subprocess.check_output(
        ["git", "-C", "/agent/repos/PoloWeb3info", "show", "refs/tmp/selective-4h:selective/data.py"],
        text=True,
    )
    pkg = dest / "selective"
    pkg.mkdir(exist_ok=True)
    (pkg / "__init__.py").write_text("")
    (pkg / "data.py").write_text(data)
    (pkg / "signals.py").write_text(raw)
    sys.path.insert(0, str(dest))
    from selective.data import Chart, Minute
    from selective.signals import breakout as ref_breakout
    return Chart, Minute, ref_breakout


def test_day_volume_is_not_refetched_every_scan():
    from trend_bot.engine import Engine

    class Api:
        def __init__(self):
            self.limits = []

        def klines(self, symbol, interval, limit=250, max_age=None):
            self.limits.append(limit)
            end = aligned_now() if limit >= 1500 else aligned_now() + 60
            rows = []
            start = end - 1440 * 60
            count = 1440 if limit >= 1500 else limit
            if limit < 1500:
                start = end - count * 60
            for i in range(count):
                rows.append({"time": start + i * 60, "open": 100, "high": 100, "low": 100, "close": 100, "quote_volume": 20000})
            return rows

    engine = Engine.__new__(Engine)
    engine.api = Api()
    engine._day_volume = {}
    engine._day_bars = {}
    engine._day_lock = __import__("threading").Lock()
    engine._seed_bucket = 0
    engine._seed_used = 0
    now = aligned_now()
    first = engine._cached_day_volume("BTCUSDT", now + 10)
    second = engine._cached_day_volume("BTCUSDT", now + 40)
    assert first >= 20_000_000
    assert second == first
    assert engine.api.limits == [1500]
    rolled = engine._cached_day_volume("BTCUSDT", now + 70)
    assert rolled is not None
    assert engine.api.limits[-1] == 5
    short = engine._retest_minutes("BTCUSDT")
    assert engine.api.limits[-1] == 40
    assert short


def test_scan_gap_wick_cancels_after_price_returns(tmp_path, monkeypatch):
    from trend_bot.engine import Engine

    confirmed = aligned_now()
    plan = breakout("BTCUSDT", bars_for(1, confirmed), confirmed + 90)
    setup = plan.as_setup(30_000_000)
    book = LiveBook(tmp_path / "live.json")
    book.state["signal_rule"] = "four_hour_inside"
    book.save_setup(setup)

    class Api:
        def last_price(self, symbol):
            return 100.1

        def klines(self, symbol, interval, limit=250, max_age=None):
            if limit >= 1500:
                rows = []
                start = confirmed - 1440 * 60
                for i in range(1440):
                    rows.append({"time": start + i * 60, "open": 100.1, "high": 100.1, "low": 100.1, "close": 100.1, "quote_volume": 20000})
                return rows
            return [{"time": confirmed + 60, "open": 100.1, "high": 100.1, "low": 99.9, "close": 100.1, "quote_volume": 1}]

    monkeypatch.setattr("trend_bot.engine.time.time", lambda: confirmed + 180)
    engine = Engine.__new__(Engine)
    engine.book = book
    engine.api = Api()
    engine.last_error = ""
    engine._day_volume = {}
    engine._day_bars = {}
    engine._day_lock = __import__("threading").Lock()
    engine._seed_bucket = 0
    engine._seed_used = 0
    engine._review_four_hour()
    assert book.pending_setups() == {}


def test_missing_auto_trade_stays_paused_on_restart(tmp_path):
    from trend_bot.engine import Engine

    engine = Engine(tmp_path)
    assert engine.auto_trade is False
    engine.book.state["auto_trade"] = False
    engine.book.save()
    again = Engine(tmp_path)
    assert again.auto_trade is False
    again.book.state["auto_trade"] = True
    again.book.save()
    restored = Engine(tmp_path)
    assert restored.auto_trade is True
    assert restored.book.state["signal_rule"] == "four_hour_inside"


def test_live_snapshot_reports_four_r(tmp_path):
    book = LiveBook(tmp_path / "live.json")
    assert book.snapshot()["rr_target"] == 4.0


def test_parity_with_reference_breakout():
    loaded = _reference_breakout()
    assert loaded, "reference bundle is required for parity"
    Chart, Minute, ref_breakout = loaded
    now = aligned_now()
    for direction in (1, -1):
        chart = Chart()
        bars = bars_for(direction, now)
        chart.closed.extend(bars[:3])
        chart.now = now
        ref = ref_breakout("BTCUSDT", chart)
        live = breakout("BTCUSDT", bars, now)
        assert ref and live
        assert (live.side, live.level, live.stop, live.low, live.high, live.confirmed) == (
            ref.side, ref.level, ref.stop, ref.low, ref.high, ref.confirmed
        )
        assert live.take == ref.take


def test_expired_or_startup_candidate_is_not_a_trade_signal():
    confirmed = aligned_now()
    bars = bars_for(1, confirmed)
    # Same shape as the live ALGO case: confirmed before this process started, window already closed.
    stale = chart_read("ALGOUSDT", bars, confirmed + 2400, 100.1, None, confirmed + 600)
    assert stale["side"] == "WAIT"
    assert stale["issue_state"] == "startup_skip"
    assert stale["entry_ok"] is False
    assert stale["zone_low"] == 0
    assert "not issued" in stale["reason"]
    assert [step["name"] for step in stale["plan_steps"]] == ["closed 4h", "inside bar", "breakout close", "retest"]
    assert stale["plan_steps"][3]["state"] == "WAIT"

    expired = chart_read("ALGOUSDT", bars, confirmed + 2400, 100.1, None, confirmed - 10)
    assert expired["side"] == "WAIT"
    assert expired["issue_state"] == "expired"
    assert "window closed" in expired["reason"]

    waiting = chart_read("BTCUSDT", bars, confirmed + 90, 100.1, None, confirmed - 10)
    assert waiting["side"] == "WAIT"
    assert waiting["issue_state"] == "unissued"
    assert waiting["candidate_side"] == "LONG"


def test_issued_pending_stays_a_four_hour_signal():
    confirmed = aligned_now()
    plan = breakout("BTCUSDT", bars_for(1, confirmed), confirmed + 90)
    pending = plan.as_setup(30_000_000)
    read = chart_read("BTCUSDT", bars_for(1, confirmed), confirmed + 90, 100.1, pending, confirmed - 10)
    assert read["side"] == "LONG"
    assert read["issue_state"] == "issued"
    assert read["entry_ok"] is True
    assert read["zone_low"] == plan.low
    assert read["pattern"] == "inside bar breakout"


def test_scan_board_hides_unissued_candidate_and_shows_issued_pending(tmp_path, monkeypatch):
    from trend_bot.engine import Engine

    confirmed = aligned_now()
    plan = breakout("BTCUSDT", bars_for(1, confirmed), confirmed + 90)
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: confirmed + 2400)
    engine = Engine.__new__(Engine)
    engine.book = LiveBook(tmp_path / "live.json")
    engine.started_at = confirmed + 600
    engine.lock = __import__("threading").Lock()
    engine.scan_lock = __import__("threading").Lock()
    engine.signals = []
    engine.selected = "BTCUSDT"
    engine.last_scan_at = 0
    engine.last_error = ""
    engine.auto_trade = False
    engine.api_ok = False
    engine._sync_at = 0
    engine._day_volume = {}
    engine._day_bars = {}
    engine._day_lock = __import__("threading").Lock()
    engine._seed_bucket = 0
    engine._seed_used = 0

    class Api:
        def top_movers(self, n, min_quote_volume=0):
            return [{"symbol": "BTCUSDT", "price": 100.1, "change_pct": 1, "quote_volume": 30_000_000, "bucket": "GAINER"}]

        def klines(self, symbol, interval, limit=250, max_age=None):
            return bars_for(1, confirmed)

        def ticker_row(self, symbol):
            return {"symbol": symbol, "price": 100.1, "change_pct": 0, "quote_volume": 0, "bucket": "OPEN"}

    engine.api = Api()
    engine.book.ready = lambda: False
    engine._scan()
    row = engine.signals[0]
    assert row["symbol"] == "BTCUSDT"
    assert row["side"] == "WAIT"
    assert row["fresh"] is False
    assert row["issue_state"] == "startup_skip"
    assert engine.book.pending_setups() == {}

    engine.book.ready = lambda: True
    engine.book.save_setup(plan.as_setup(30_000_000))
    engine.auto_trade = False
    engine._scan()
    issued = engine.signals[0]
    assert issued["side"] == "LONG"
    assert issued["fresh"] is True
    assert issued["issue_state"] == "issued"
    assert "BTCUSDT" in engine.book.pending_setups()


def test_old_analysis_paths_are_removed():
    from pathlib import Path

    root = Path("trend_bot")
    assert not (root / "strategy.py").exists()
    assert not (root / "strategy_legacy.py").exists()
    engine = (root / "engine.py").read_text()
    assert "confirm_entry" not in engine
    assert "_analyze_row" not in engine
    assert "_arm_setup" not in engine
    assert "profit_swing_break" not in engine
    script = (root / "static" / "app.js").read_text()
    assert "rejection" not in script
    assert '[4, "rejection"]' not in script
