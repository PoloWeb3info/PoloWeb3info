"""2h analysis runs the 4h rule on 2h candles and can never reach orders or 4h plan slots."""

import ast
import json
import random
from pathlib import Path

import httpx
import pytest

from trend_bot.binance import BinancePublic
from trend_bot.engine import Engine
from trend_bot.four_hour import FOUR_HOURS, breakout, chart_read, dhaka_day, setup_view
from trend_bot.two_hour import KLINE_LIMIT, TWO_HOURS, TwoHourWatch, day_volume, read_two_hour

NOW = 1_783_468_800  # aligned to both 4h and 2h
QUOTE = 2_000_000  # twelve 2h bars make 24M


def candle(stamp, o, h, l, c, quote=QUOTE):
    return {"time": stamp, "open": o, "high": h, "low": l, "close": c, "quote_volume": quote}


def series(step, last, now=NOW, quote=QUOTE):
    """Neutral history, then the given closed candles, then the forming one. History makes no inside bar."""
    count = 15 - len(last)
    bars = [candle(now - (count + len(last) - i) * step, 90 + i, 92 + i, 89 + i, 91 + i, quote) for i in range(count)]
    bars += [candle(now - (len(last) - i) * step, *row, quote) for i, row in enumerate(last)]
    return bars + [candle(now, last[-1][3], last[-1][3], last[-1][3], last[-1][3], 1)]


LONG = [(98, 100, 97, 99), (98.5, 99.5, 97.5, 99), (99, 100.4, 98.8, 100.2)]
SHORT = [(102, 103, 100, 101), (101.5, 102.5, 100.5, 101), (101, 101.2, 99.6, 99.8)]
READY = [(97, 99, 96, 98), (98, 102, 97, 101), (100, 101, 98, 100.5)]
TOO_FAR = [(98, 100, 97, 99), (98.5, 99.5, 97.5, 99), (99, 101.6, 98.8, 101.4)]


class Api:
    def __init__(self, two=None, four=None):
        self.two = two or series(TWO_HOURS, LONG)
        self.four = four or series(FOUR_HOURS, READY)
        self.calls = []
        self.fail = None

    def klines(self, symbol, interval, limit=250, max_age=None, tries=4):
        self.calls.append((symbol, interval, limit, tries))
        if interval == "2h":
            if self.fail:
                raise self.fail
            return self.two
        if interval == "4h":
            return self.four
        now = int(getattr(self, "now", NOW + 10))
        stamp = now - now % 60
        return [candle(stamp - (limit - 1 - i) * 60, 100.1, 100.1, 100.1, 100.1, 20_000) for i in range(limit)]

    def top_movers(self, n, min_quote_volume=0):
        return [{"symbol": "BTCUSDT", "price": 100.1, "change_pct": 1, "quote_volume": 30_000_000, "bucket": "GAINER"}]


class NoOrders:
    """Any signed call made for a 2h setup fails the test."""

    def known_filters(self, symbol):
        return {"step": "0.001", "tick": "0.01", "min_qty": 0.001, "min_notional": 5}

    def filters(self, symbol):
        return self.known_filters(symbol)

    filter_note = ""

    def __getattr__(self, name):
        raise AssertionError(f"2h analysis touched the signed client: {name}")


def engine_at(tmp_path, monkeypatch, api, now=NOW + 10):
    clock = {"now": now}
    monkeypatch.setattr("trend_bot.engine.time.time", lambda: clock["now"])
    engine = Engine(tmp_path)
    engine.api = api
    engine.started_at = NOW - 600
    engine.two_hour = TwoHourWatch(api, engine.started_at)
    return engine, clock


def follow(prices, api=None, started=NOW - 600, first=10, gap=20):
    watch = TwoHourWatch(api or Api(), started)
    for i, price in enumerate(prices):
        now = NOW + first + i * gap
        watch.step([("BTCUSDT", price)], now, now)
    return watch.reads["BTCUSDT"]


@pytest.mark.parametrize("rows,side", [(LONG, "LONG"), (SHORT, "SHORT")])
def test_two_hour_uses_the_same_rule_on_its_own_candles(rows, side):
    two = breakout("X", series(TWO_HOURS, rows), NOW, TWO_HOURS)
    four = breakout("X", series(FOUR_HOURS, rows), NOW)
    assert two.side == four.side == side
    assert (two.low, two.high, two.stop, two.take, two.expires) == (four.low, four.high, four.stop, four.take, four.expires)
    assert two.rationale.startswith("2h") and four.rationale.startswith("4h")


def test_forming_candle_is_not_used():
    bars = series(TWO_HOURS, LONG)
    assert breakout("X", bars, NOW - 1, TWO_HOURS) is None
    assert breakout("X", bars, NOW, TWO_HOURS)


def test_display_never_disagrees_with_the_rule():
    rng = random.Random(7)
    stages = set()
    for _ in range(20000):
        rows = []
        for _ in range(3):
            low = 100 + rng.uniform(-0.6, 0.2)
            high = low + rng.uniform(0.1, 1.2)
            rows.append((rng.uniform(low, high), high, low, rng.uniform(low, high)))
        step = rng.choice([TWO_HOURS, FOUR_HOURS])
        bars = series(step, rows)
        plan = breakout("X", bars, NOW, step)
        view = setup_view("X", bars, NOW, step)
        stages.add(view["stage"])
        assert (view["breakout_state"] == "PASS") == (plan is not None)
        if view["breakout_state"] != "WAIT":
            assert view["inside_state"] == "PASS"
        assert "outside the allowed range" not in view["reason"]
    assert stages == {"none", "inside_ready", "failed", "breakout"}


def test_four_hour_inside_bar_shows_pass_before_a_breakout():
    ready = chart_read("X", series(FOUR_HOURS, READY), NOW + 90, 100, None, 0)
    assert [s["state"] for s in ready["plan_steps"]] == ["PASS", "PASS", "WAIT", "WAIT"]
    assert ready["mother_time"] == NOW - 2 * FOUR_HOURS and ready["inside_time"] == NOW - FOUR_HOURS
    assert ready["breakout_time"] == 0
    assert ready["side"] == "WAIT" and ready["entry_ok"] is False and ready["issue_state"] == "none"
    assert "inside bar ready" in ready["reason"] and "Dhaka" in ready["reason"]

    far = chart_read("X", series(FOUR_HOURS, TOO_FAR), NOW + 90, 100, None, 0)
    assert [s["state"] for s in far["plan_steps"]] == ["PASS", "PASS", "FAIL", "WAIT"]
    assert "1.40% past the mother high" in far["reason"]


def test_two_hour_steps_and_status():
    ready = read_two_hour("X", series(TWO_HOURS, READY), NOW + 90, 100)
    assert ready["state"] == "inside_ready" and ready["active"] and ready["setup_side"] == ""
    waiting = read_two_hour("X", series(TWO_HOURS, LONG), NOW + 90, 100.5)
    assert waiting["state"] == "waiting" and waiting["status_text"] == "LONG waiting for retest"
    assert (waiting["zone_low"], waiting["zone_high"]) == (100, 100.2)
    for read in (ready, waiting):
        assert read["side"] == "WAIT" and read["entry_ok"] is False and read["analysis_only"] is True


@pytest.mark.parametrize("prices,state,step", [
    ([100.5, 100.5, 100.5, 100.1, 99.0], "retest", "PASS"),
    ([100.5, 99.9, 100.1, 100.1], "breached", "FAIL"),
    ([100.5, 104.0, 100.1, 100.1], "target_passed", "FAIL"),
    ([100.1, 100.1], "waiting", "WAIT"),  # inside the zone, but before 60 seconds
])
def test_first_retest_event_is_kept(prices, state, step):
    read = follow(prices)
    assert read["state"] == state
    assert read["plan_steps"][3]["state"] == step


def test_expiry_and_watch_gap_are_reported():
    steady = follow([100.5] * 92)
    assert steady["state"] == "expired" and "not watched" not in steady["reason"]
    late = follow([100.5], first=900)
    assert late["state"] == "waiting" and "not watched for the whole window" in late["reason"]


def test_volume_and_startup_gates():
    thin = follow([100.5], Api(two=series(TWO_HOURS, LONG, quote=1_000_000)))
    assert thin["state"] == "low_volume" and "12.0M" in thin["reason"] and not thin["active"]
    assert day_volume(series(TWO_HOURS, LONG)[5:], NOW) is None
    skipped = follow([100.5], started=NOW + 5)
    assert skipped["state"] == "startup_skip" and not skipped["active"]


def test_each_coin_is_read_once_per_close_and_paced():
    api = Api()
    watch = TwoHourWatch(api, 0)
    rows = [(f"C{i}USDT", 100.5) for i in range(7)]
    watch.step(rows, NOW + 4, NOW + 4)
    assert len(api.calls) == 7
    watch.step(rows, NOW + 6, NOW + 6)
    assert len(api.calls) == 7
    assert set(api.calls) == {(symbol, "2h", KLINE_LIMIT, 1) for symbol, _ in rows}


def test_unfinished_candle_is_retried_not_accepted():
    api = Api(two=series(TWO_HOURS, LONG)[:-1])
    watch = TwoHourWatch(api, 0)
    for second in range(4, 16, 2):
        watch.step([("BTCUSDT", 100.5)], NOW + second, NOW + second)
    assert watch.reads == {} and len(api.calls) == 2


@pytest.mark.parametrize("code,pause", [(429, 600), (418, 1800), (403, 1800), (500, 60)])
def test_exchange_refusal_pauses_only_two_hour(code, pause):
    api = Api()
    request = httpx.Request("GET", "https://example.test")
    api.fail = httpx.HTTPStatusError("no", request=request, response=httpx.Response(code, request=request))
    watch = TwoHourWatch(api, 0)
    rows = [("AUSDT", 1.0), ("BUSDT", 1.0)]
    for second in range(10, 10 + pause, 2):
        watch.step(rows, NOW + second, NOW + second)
    if code in {429, 418, 403}:
        assert len(api.calls) == 1
        watch.step(rows, NOW + 10 + pause, NOW + 10 + pause)
        assert len(api.calls) == 2
    else:
        # A non-limit refusal retries that coin. It does not pause the whole 2h watch.
        assert watch.paused_until == 0
        assert len(api.calls) >= 2


def test_no_reads_while_the_four_hour_scan_is_late():
    api = Api()
    TwoHourWatch(api, 0).step([("BTCUSDT", 100.5)], NOW, NOW + 60)
    assert api.calls == []


def test_single_try_sends_one_request_on_429(monkeypatch):
    monkeypatch.setattr("trend_bot.binance.time.sleep", lambda _: None)
    sent = []

    def answer(request):
        sent.append(request)
        return httpx.Response(429)

    api = BinancePublic()
    api._client = httpx.Client(transport=httpx.MockTransport(answer))
    with pytest.raises(httpx.HTTPStatusError):
        api.klines("BTCUSDT", "2h", 16, max_age=0, tries=1)
    assert len(sent) == 1
    from trend_bot.ban_guard import BinancePaused

    with pytest.raises(BinancePaused):
        api.klines("BTCUSDT", "4h", 8, max_age=0)
    assert len(sent) == 1


def test_two_hour_breakout_creates_no_plan_slot_or_order(tmp_path, monkeypatch):
    engine, clock = engine_at(tmp_path, monkeypatch, Api())
    engine.book.client = NoOrders()
    monkeypatch.setattr(engine, "_sync_book", lambda force=False: None)
    monkeypatch.setattr(engine.book, "adopt_missing", lambda signals: None)
    engine.auto_trade = True
    assert engine.book.ready()
    engine.book.save()
    before = json.loads((tmp_path / "live.json").read_text())
    for second in range(10, 200, 10):
        clock["now"] = NOW + second
        engine.api.now = clock["now"]
        engine._scan()
        engine.two_hour.step([("BTCUSDT", 100.1)], clock["now"], clock["now"])
    assert engine.two_hour.reads["BTCUSDT"]["state"] == "retest"
    assert engine.book.pending_setups() == {}
    assert engine.book.issued_today(dhaka_day(NOW)) == 0
    assert json.loads((tmp_path / "live.json").read_text()) == before
    state = engine.state()
    assert state["signals"][0]["side"] == "WAIT" and state["signals"][0]["fresh"] is False
    assert state["longs"] == 0 and state["pending_count"] == 0 and state["issued_today"] == 0
    assert state["two_hour"]["rows"]["BTCUSDT"]["state"] == "retest"
    assert state["two_hour"]["analysis_only"] is True


def test_both_frames_together_issue_and_order_only_the_four_hour_plan(tmp_path, monkeypatch):
    engine, clock = engine_at(tmp_path, monkeypatch, Api(four=series(FOUR_HOURS, LONG)))
    engine.book.client = NoOrders()
    monkeypatch.setattr(engine, "_sync_book", lambda force=False: None)
    monkeypatch.setattr(engine.book, "adopt_missing", lambda signals: None)
    orders = []
    monkeypatch.setattr(engine.book, "open_trade", lambda order: orders.append(order) or {"symbol": order["symbol"]})
    engine.api.last_price = lambda symbol: 100.1
    engine.api.mark_price = lambda symbol: 100.1
    engine.auto_trade = True
    for second in range(10, 200, 10):
        clock["now"] = NOW + second
        engine.api.now = clock["now"]
        engine._scan()
        engine.two_hour.step([("BTCUSDT", 100.1)], clock["now"], clock["now"])
    assert engine.two_hour.reads["BTCUSDT"]["state"] == "retest"
    assert engine.book.issued_today(dhaka_day(NOW)) == 1
    assert [(order["pattern_tf"], order["mother_time"]) for order in orders] == [("4h", NOW - 3 * FOUR_HOURS)]


def test_two_hour_failure_does_not_reach_the_four_hour_error(tmp_path, monkeypatch):
    api = Api()
    api.fail = RuntimeError("timeout")
    engine, clock = engine_at(tmp_path, monkeypatch, api)
    engine._scan()
    engine.two_hour.step([("BTCUSDT", 100.1)], clock["now"], clock["now"])
    assert engine.two_hour.error and engine.last_error == ""


def test_two_hour_chart_is_separate_from_a_four_hour_order(tmp_path, monkeypatch):
    engine, clock = engine_at(tmp_path, monkeypatch, Api())
    plan = breakout("BTCUSDT", series(FOUR_HOURS, SHORT), NOW)
    engine.book.save_setup(plan.as_setup(30_000_000))
    before = (tmp_path / "live.json").read_text()
    chart = engine.chart("BTCUSDT", "2h")
    assert chart["interval"] == "2h"
    assert chart["signal"]["analysis_tf"] == "2h" and chart["signal"]["setup_side"] == "LONG"
    assert chart["pending"] is None and chart["position"] is None
    assert chart["four_hour_order"] == {"kind": "pending", "side": "SHORT"}
    assert (tmp_path / "live.json").read_text() == before
    four = engine.chart("BTCUSDT", "4h")
    assert four["pending"]["side"] == "SHORT" and "analysis_tf" not in four["signal"]


def test_two_hour_module_cannot_import_order_code():
    tree = ast.parse(Path("trend_bot/two_hour.py").read_text())
    names = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
    assert not names & {"trend_bot.live", "trend_bot.keys", "trend_bot.engine", "trend_bot.paper"}
    engine = Path("trend_bot/engine.py").read_text()
    # 4H issue and review stay on the 4H path. Shared entry recheck may read 2H limits only for a 2H setup.
    for name in ("_issue_four_hour", "_review_four_hour", "_try_four_hour_entries"):
        assert "two_hour" not in engine.split(f"def {name}")[1].split("\n    def ")[0]


def test_dashboard_labels_two_hour_as_analysis():
    page = Path("trend_bot/static/index.html").read_text()
    script = Path("trend_bot/static/app.js").read_text()
    assert 'data-tf="2h"' in page and "2H analysis" in page
    assert "2H analysis only · no orders" in script
    assert 'viewTf === "2h" && String((data.pending || {}).pattern_tf || "") !== "2h"' in script
