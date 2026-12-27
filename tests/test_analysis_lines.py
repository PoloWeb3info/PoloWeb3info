"""Chart lines and step notes come from the rule's own candles, and never show a stop or target."""

import threading

import pytest

from test_two_hour import FOUR_HOURS, LONG, NOW, READY, SHORT, TOO_FAR, TWO_HOURS, Api, candle, engine_at, series
from trend_bot.four_hour import breakout, chart_read, close_range, setup_view, show_price
from trend_bot.two_hour import read_two_hour

NONE = [(97, 99, 96, 98), (98, 100, 96.5, 99.5), (99.5, 101, 98, 100.6)]


def read(rows, step, **kw):
    if step == TWO_HOURS:
        return read_two_hour("X", series(step, rows), NOW + 90, 100.1)
    return chart_read("X", series(step, rows), NOW + 90, 100.1, None, 0, **kw)


def lines(result):
    return [(row["title"], round(row["price"], 6)) for row in result["levels"]]


@pytest.mark.parametrize("step", [TWO_HOURS, FOUR_HOURS])
def test_lines_follow_the_current_step(step):
    assert lines(read(NONE, step)) == [("Mother high", 100), ("Mother low", 96.5)]
    assert lines(read(READY, step)) == [
        ("Mother high", 102), ("Mother low", 97),
        ("Long min", 102.051), ("Long max", 102.255), ("Short min", 96.9515), ("Short max", 96.7575),
    ]
    assert lines(read(TOO_FAR, step)) == [("Mother high", 100), ("Mother low", 97), ("Long min", 100.05), ("Long max", 100.25)]
    assert lines(read(LONG, step)) == [("Retest high", 100.2), ("Mother high / retest low", 100), ("Mother low", 97)]
    assert lines(read(SHORT, step)) == [("Mother high", 103), ("Mother low / retest high", 100), ("Retest low", 99.8)]


@pytest.mark.parametrize("side,rows", [("LONG", LONG), ("SHORT", SHORT)])
def test_drawn_limits_are_where_the_rule_changes_its_answer(side, rows):
    mother = series(FOUR_HOURS, rows)[-4]
    near, far = close_range(mother, side)
    sign = 1 if side == "LONG" else -1
    opened = rows[-1][0]

    def accepted(close):
        bar = (opened, max(opened, close) + 0.001, min(opened, close) - 0.001, close)
        return breakout("X", series(FOUR_HOURS, [*rows[:2], bar]), NOW) is not None

    nudge = 1e-6 * sign
    assert accepted(near + nudge) and not accepted(near - nudge)
    assert accepted(far - nudge) and not accepted(far + nudge)


@pytest.mark.parametrize("step", [TWO_HOURS, FOUR_HOURS])
@pytest.mark.parametrize("rows", [NONE, READY, TOO_FAR, LONG, SHORT])
def test_every_step_explains_itself_and_no_stop_or_target_is_drawn(step, rows):
    result = read(rows, step)
    assert all(row["detail"] for row in result["plan_steps"])
    plan = breakout("X", series(step, rows), NOW + 90, step)
    if plan:
        drawn = {round(row["price"], 9) for row in result["levels"]}
        assert round(plan.stop, 9) not in drawn and round(plan.take, 9) not in drawn


def test_step_notes_name_the_actual_numbers():
    none = read(NONE, FOUR_HOURS)["plan_steps"]
    assert none[1]["detail"] == "Last candle broke out of the one before: high 101 is not below 100."
    assert none[2]["detail"] == "Needs an inside bar first."
    ready = read(READY, FOUR_HOURS)["plan_steps"]
    assert "98 to 101 sits inside 97 to 102" in ready[1]["detail"]
    assert "LONG needs a close 102.051 to 102.255, SHORT 96.7575 to 96.9515" in ready[2]["detail"]
    assert "1.40% past the mother high" in read(TOO_FAR, FOUR_HOURS)["plan_steps"][2]["detail"]


def test_pending_plan_uses_its_own_zone():
    plan = breakout("X", series(FOUR_HOURS, SHORT), NOW)
    result = chart_read("X", series(FOUR_HOURS, SHORT), NOW + 90, 99.9, plan.as_setup(3e7), 0)
    assert lines(result) == [("Mother high", 103), ("Mother low / retest high", 100), ("Retest low", 99.8)]
    assert result["issue_state"] == "issued"


def test_small_prices_stay_readable():
    assert show_price(0.0000123456) == "0.0000123456"
    assert show_price(0.0179889) == "0.0179889"
    assert show_price(50421.0) == "50421"
    assert show_price(100) == "100"


def test_unissued_and_ended_plans_say_why(tmp_path, monkeypatch):
    engine, clock = engine_at(tmp_path, monkeypatch, Api(four=series(FOUR_HOURS, LONG)))
    bars = series(FOUR_HOURS, LONG)
    plan = breakout("BTCUSDT", bars, NOW + 10)
    before = dict(engine.book.state)
    assert engine._issue_status(None) == {}
    assert engine._issue_status(plan) == {"gate": "Auto is paused.", "trade_block": ""}
    engine.auto_trade = True
    assert "not complete" in engine._issue_status(plan)["gate"]
    engine._day_volume["BTCUSDT"] = (NOW, 7_200_000.0)
    assert engine._issue_status(plan) == {"gate": "24h volume is 7.2M USDT; the minimum is 20M.", "trade_block": ""}
    engine._day_volume["BTCUSDT"] = (NOW, 30_000_000.0)
    assert engine._issue_status(plan) == {"gate": "The next scan will check it.", "trade_block": ""}
    assert engine.api.calls == [] and engine.book.state == before

    from trend_bot.four_hour import dhaka_day
    engine.book.record_issue(dhaka_day(NOW), "a")
    engine.book.record_issue(dhaka_day(NOW), "b")
    assert engine._issue_status(plan) == {"gate": "Both 4h plans for today are used.", "trade_block": ""}
    engine.book.state["issued_setups"] = [plan.key]
    ended = chart_read("BTCUSDT", bars, NOW + 90, 100.1, None, 0, **engine._issue_status(plan))
    assert ended["issue_state"] == "ended" and "was issued and has ended" in ended["reason"]
    assert ended["side"] == "WAIT" and ended["entry_ok"] is False


def test_board_rows_leave_the_lines_to_the_chart(tmp_path, monkeypatch):
    engine, clock = engine_at(tmp_path, monkeypatch, Api())
    engine._scan()
    assert "levels" not in engine.signals[0]
    for frame in ("2h", "4h", "15m"):
        assert engine.chart("BTCUSDT", frame)["signal"]["levels"]
