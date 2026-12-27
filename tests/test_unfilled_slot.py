"""An unfilled setup returns its slot only when that setting is on."""

from trend_bot.four_hour import dhaka_day
from trend_bot.live import LiveBook

DAY = 1_783_468_800  # 2026-07-08 00:00 UTC, still 2026-07-08 in Dhaka
NEXT = DAY + 86400


def book_at(tmp_path, on=False):
    book = LiveBook(tmp_path / "live.json")
    book.state["return_unfilled_slot"] = on
    book.save()
    return book


def fill(book, trade_id, opened, tf="4h"):
    book.state.setdefault("closed", []).append({
        "id": trade_id,
        "symbol": "BTCUSDT",
        "opened_at": opened,
        "pattern_tf": tf,
        "qty": 0.001,
    })
    book.save()


def test_setting_stays_off_by_default(tmp_path):
    book = LiveBook(tmp_path / "live.json")
    assert book.return_unfilled_slot() is False
    day = dhaka_day(DAY)
    assert book.record_issue(day, "a")
    assert book.record_issue(day, "b")
    assert book.issued_today(day) == 2
    assert book.record_issue(day, "c") is False


def test_unfilled_setup_returns_the_slot(tmp_path):
    book = book_at(tmp_path, on=True)
    day = dhaka_day(DAY)
    assert book.record_issue(day, "BTCUSDT:LONG:1")
    book.save_setup({"symbol": "BTCUSDT", "pattern_tf": "4h", "setup_key": "BTCUSDT:LONG:1"})
    assert book.issued_today(day) == 1
    book.drop_setup("BTCUSDT", "expired")
    assert book.issued_today(day) == 0
    assert book.record_issue(day, "ETHUSDT:LONG:1")


def test_fill_and_partial_fill_keep_the_slot(tmp_path):
    book = book_at(tmp_path, on=True)
    day = dhaka_day(DAY)
    fill(book, "full", DAY + 100)
    fill(book, "partial", DAY + 200)
    book.state["closed"][-1]["qty"] = 0.0004
    book.save()
    assert book.issued_today(day) == 2
    assert book.record_issue(day, "next") is False


def test_restart_and_date_change_keep_the_count(tmp_path):
    path = tmp_path / "live.json"
    book = LiveBook(path)
    book.state["return_unfilled_slot"] = True
    fill(book, "today", DAY + 50, "2h")
    book.save_setup({"symbol": "ETHUSDT", "pattern_tf": "2h", "setup_key": "eth"})
    again = LiveBook(path)
    day = dhaka_day(DAY)
    assert again.return_unfilled_slot() is True
    assert again.issued_two_hour_today(day) == 2
    assert again.issued_two_hour_today(dhaka_day(NEXT)) == 1
    again.drop_setup("ETHUSDT", "expired")
    assert again.issued_two_hour_today(dhaka_day(NEXT)) == 0


def test_issued_setup_holds_the_slot_before_it_is_pending(tmp_path):
    book = book_at(tmp_path, on=True)
    day = dhaka_day(DAY)
    assert book.record_issue(day, "one")
    assert book.record_issue(day, "two")
    assert book.issued_today(day) == 2
    assert book.record_issue(day, "three") is False
    book.save_setup({"symbol": "BTCUSDT", "pattern_tf": "4h", "setup_key": "one"})
    book.drop_setup("BTCUSDT", "expired")
    assert book.issued_today(day) == 1
    assert book.record_issue(day, "three")


def test_shared_mode_counts_both_frames(tmp_path):
    book = book_at(tmp_path, on=True)
    book.state["daily_limit_mode"] = "shared"
    day = dhaka_day(DAY)
    fill(book, "four", DAY + 10, "4h")
    book.save_setup({"symbol": "ETHUSDT", "pattern_tf": "2h", "setup_key": "eth"})
    assert book.issued_today(day) == 2
    assert book.record_two_hour_issue(day, "third") is False
