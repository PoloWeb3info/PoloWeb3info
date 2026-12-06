"""Admin Trade Management must show all open pairs + sane completed trades."""

from __future__ import annotations

from pathlib import Path

import pytest

from spot_ta_bot.modules.execution.engine import ExecutionEngine, OpenPosition, PendingOrder
from spot_ta_bot.modules.trade_management import TradeManagementConfig, TradeManagementEngine
from spot_ta_bot.modules.trade_placement.trade_completion import _pair_round_trip
from spot_ta_bot.runtime_registry import clear_bot, register_bot


class _Bot:
    def __init__(self) -> None:
        self.execution = ExecutionEngine(starting_capital_usdt=100.0, trading_mode="live")
        self.backend = None
        self._session_started_at = 1_700_000_000.0


@pytest.fixture()
def eng(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("TRADE_MANAGEMENT_PATH", str(tmp_path / "tm.json"))
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    (tmp_path / "status.json").write_text(
        '{"symbol":"WOO/USDT","price":0.009,"trading_mode":"live",'
        '"effective_execution_mode":"live","cycle":1,'
        '"signal":{"strategy_id":"strategy_a"},'
        '"analytics":{"open_positions":[],"recent_fills":[]}}',
        encoding="utf-8",
    )
    bot = _Bot()
    bot.execution.portfolio.position = OpenPosition(
        symbol="APT/USDT", qty=10.0, entry_px=0.37, stop_px=0.366, take_px=0.375, opened_at=1.0, size_usdt=3.7
    )
    bot.execution.portfolio.position = OpenPosition(
        symbol="WOO/USDT", qty=1000.0, entry_px=0.009, stop_px=0.0089, take_px=0.00915, opened_at=2.0, size_usdt=9.0
    )
    bot.execution.mark(0.371, symbol="APT/USDT")
    bot.execution.mark(0.0091, symbol="WOO/USDT")
    bot.execution.portfolio.pending_orders.extend(
        [
            PendingOrder(
                order_id="sl_apt",
                symbol="APT/USDT",
                side="sell",
                order_type="stop_loss",
                qty=10.0,
                price=0.366,
                status="open",
                created_at=1.0,
                meta={"protective": True},
            ),
            PendingOrder(
                order_id="sl_btc_stale",
                symbol="BTC/USDT",
                side="sell",
                order_type="stop_loss",
                qty=0.001,
                price=40000.0,
                status="open",
                created_at=1.0,
                meta={"protective": True},
            ),
            PendingOrder(
                order_id="entry_1",
                symbol="JUP/USDT",
                side="buy",
                order_type="entry",
                qty=50.0,
                price=0.21,
                status="open",
                created_at=3.0,
                meta={"style": "marketable_limit"},
            ),
        ]
    )
    register_bot(bot)
    yield TradeManagementEngine(TradeManagementConfig())
    clear_bot()


def test_open_positions_lists_all_pairs(eng: TradeManagementEngine) -> None:
    snap = eng.snapshot()
    symbols = {r["symbol"] for r in snap["open_positions"]}
    assert symbols == {"APT/USDT", "WOO/USDT"}
    assert snap["counts"]["open_positions"] == 2


def test_settle_counts_tp_sl() -> None:
    rows = [
        {"settle": "tp", "status": "TP Hit", "net_pnl": 0.3},
        {"settle": "tp", "status": "TP Hit", "net_pnl": 0.2},
        {"settle": "sl", "status": "SL Hit", "net_pnl": -0.1},
        {"settle": "partial_tp", "status": "Partial TP Hit", "net_pnl": 0.05},
    ]
    s = TradeManagementEngine._settle_counts(rows)
    assert s["tp_hits"] == 2
    assert s["sl_hits"] == 1
    assert s["partial_tp_hits"] == 1
    assert s["total_settled"] == 4
    assert abs(s["tp_pnl_usdt"] - 0.55) < 1e-9
    assert abs(s["sl_pnl_usdt"] - (-0.1)) < 1e-9


def test_pending_drops_stale_protective_keeps_entries(eng: TradeManagementEngine) -> None:
    snap = eng.snapshot()
    pending = snap["pending_orders"]
    ids = {p["order_id"] for p in pending}
    assert "sl_apt" in ids
    assert "entry_1" in ids
    assert "sl_btc_stale" not in ids


def test_pair_round_trip_is_symbol_scoped() -> None:
    fills = [
        {"side": "buy", "symbol": "BTC/USDT", "qty": 0.001, "price": 50000.0, "ts": 1.0},
        {"side": "buy", "symbol": "WOO/USDT", "qty": 1000.0, "price": 0.009, "ts": 2.0},
        {"side": "sell", "symbol": "WOO/USDT", "qty": 1000.0, "price": 0.00915, "ts": 3.0},
    ]
    buys, sells, last = _pair_round_trip(fills)
    assert last is not None
    assert last["symbol"] == "WOO/USDT"
    assert len(buys) == 1
    assert buys[0]["symbol"] == "WOO/USDT"
    assert sells[0]["price"] == 0.00915


def test_sane_close_filters_contaminated(eng: TradeManagementEngine) -> None:
    bad = {
        "entry_price": 0.37,
        "current_price": 1438.0,
        "position_quantity": 26.0,
        "net_pnl": 37000.0,
    }
    wild_move = {
        "entry_price": 0.2888,
        "current_price": 0.2171,
        "position_quantity": 91.3,
        "net_pnl": -6.56,
    }
    good = {
        "entry_price": 0.00873,
        "current_price": 0.00886,
        "position_quantity": 2243.0,
        "net_pnl": 0.29,
    }
    assert eng._sane_close_row(bad) is False
    assert eng._sane_close_row(wild_move) is False
    assert eng._sane_close_row(good) is True


def test_one_buy_one_history_row() -> None:
    """Same pair + same entry buy collapses to one TP Hit / SL Hit row."""
    eng = TradeManagementEngine()
    rows = [
        {
            "symbol": "BTC/USDT",
            "position_quantity": 0.0004,
            "entry_price": 95000.0,
            "current_price": 95900.0,
            "net_pnl": 0.36,
            "closed_at": 1000.0,
            "source": "trade_completions",
            "settle": "tp",
            "status": "TP Hit",
        },
        {
            "symbol": "BTC/USDT",
            "position_quantity": 0.0004,
            "entry_price": 95010.0,  # ~same buy
            "current_price": 95920.0,
            "net_pnl": 0.36,
            "closed_at": 1080.0,
            "source": "binance_mytrades",
            "settle": "tp",
            "status": "TP Hit",
        },
    ]
    out = eng._dedupe_completed_rows(rows)
    assert len(out) == 1
    assert out[0]["source"] == "trade_completions"


def test_classify_tp_sl_hit_labels() -> None:
    tp = TradeManagementEngine.classify_settle_status(
        exit_reason="take_profit", entry_price=0.00873, exit_price=0.00886
    )
    assert tp["status"] == "TP Hit"
    assert tp["exit_reason"] == "TP Hit"
    assert tp["settle"] == "tp"
    sl = TradeManagementEngine.classify_settle_status(
        exit_reason="stop_loss", entry_price=0.00876, exit_price=0.00867
    )
    assert sl["status"] == "SL Hit"
    assert sl["exit_reason"] == "SL Hit"
    inferred_tp = TradeManagementEngine.classify_settle_status(
        exit_reason="exchange_fill", entry_price=0.00873, exit_price=0.00886, net_pnl=0.29
    )
    assert inferred_tp["status"] == "TP Hit"
    assert inferred_tp["exit_reason"] == "TP Hit"
    inferred_sl = TradeManagementEngine.classify_settle_status(
        exit_reason="exchange_fill", entry_price=0.00876, exit_price=0.00867, net_pnl=-0.2
    )
    assert inferred_sl["status"] == "SL Hit"
    partial = TradeManagementEngine.classify_settle_status(
        exit_reason="partial_take_profit", entry_price=0.37, exit_price=0.376, partial=True
    )
    assert partial["status"] == "Partial TP Hit"


def test_humanize_entry_and_apply_settle() -> None:
    eng = TradeManagementEngine()
    assert eng.humanize_entry_reason("binance_fifo") == "Live buy (Binance)"
    row = eng._apply_settle(
        {
            "entry_reason": "binance_fifo",
            "exit_reason": "exchange_fill",
            "entry_price": 0.00873,
            "current_price": 0.00886,
            "net_pnl": 0.29,
            "stop_loss": 0.00864,
            "take_profit": 0.00886,
        }
    )
    assert row["entry_reason"] == "Live buy (Binance)"
    assert row["exit_reason"] == "TP Hit"
    assert row["status"] == "TP Hit"


def test_aggregate_fifo_and_dedupe_same_pair() -> None:
    eng = TradeManagementEngine()
    lots = [
        {"qty": 701.0, "entry_px": 0.02433, "price": 0.02469, "pnl": 0.25, "fee": 0.01, "ts": 1000.0},
        {"qty": 115.9, "entry_px": 0.02433, "price": 0.02469, "pnl": 0.04, "fee": 0.002, "ts": 1000.5},
    ]
    agg = eng._aggregate_fifo_lots(lots)
    assert len(agg) == 1
    assert abs(agg[0]["qty"] - 816.9) < 1e-9
    rows = [
        {
            "symbol": "MUBARAK/USDT",
            "position_quantity": 816.9,
            "entry_price": 0.02433,
            "current_price": 0.02469,
            "net_pnl": 0.29,
            "closed_at": 1000.0,
            "source": "trade_completions",
            "trade_id": "done_1",
        },
        {
            "symbol": "MUBARAK/USDT",
            "position_quantity": 816.9,
            "entry_price": 0.02433,
            "current_price": 0.02469,
            "net_pnl": 0.29,
            "closed_at": 1001.0,
            "source": "binance_mytrades",
            "trade_id": "bn_1",
        },
        {
            "symbol": "WOO/USDT",
            "position_quantity": 2243.0,
            "entry_price": 0.00873,
            "current_price": 0.00886,
            "net_pnl": 0.29,
            "closed_at": 2000.0,
            "source": "binance_mytrades",
            "trade_id": "bn_2",
        },
    ]
    out = eng._dedupe_completed_rows(rows)
    assert len(out) == 2
    symbols = {r["symbol"] for r in out}
    assert symbols == {"MUBARAK/USDT", "WOO/USDT"}


def test_session_rows_drop_old_and_dedupe_same_order(monkeypatch: pytest.MonkeyPatch) -> None:
    import time as _time

    now = _time.time()
    monkeypatch.setenv("TRADE_SETTLE_LOOKBACK_SEC", "86400")
    eng = TradeManagementEngine()
    rows = [
        # Pre-lookback historical RAY — must not count.
        {
            "symbol": "RAY/USDT",
            "position_quantity": 100.0,
            "entry_price": 1.0,
            "current_price": 1.02,
            "net_pnl": 2.0,
            "closed_at": now - 10 * 86400.0,
            "settle": "tp",
            "status": "TP Hit",
            "source": "binance_mytrades",
        },
        # Same WOO buy twice (completion + binance fragment) → 1 history.
        {
            "symbol": "WOO/USDT",
            "position_quantity": 2243.0,
            "entry_price": 0.00873,
            "current_price": 0.00886,
            "net_pnl": 0.29,
            "closed_at": now - 600.0,
            "settle": "tp",
            "status": "TP Hit",
            "source": "trade_completions",
        },
        {
            "symbol": "WOO/USDT",
            "position_quantity": 2259.0,
            "entry_price": 0.00873,
            "current_price": 0.00886,
            "net_pnl": 0.30,
            "closed_at": now - 590.0,
            "settle": "tp",
            "status": "TP Hit",
            "source": "binance_mytrades",
        },
        # Later distinct buy/SL — keep as second history.
        {
            "symbol": "WOO/USDT",
            "position_quantity": 2177.0,
            "entry_price": 0.00880,
            "current_price": 0.00870,
            "net_pnl": -0.22,
            "closed_at": now - 60.0,
            "settle": "sl",
            "status": "SL Hit",
            "source": "binance_mytrades",
        },
    ]
    scoped = eng._session_completed_rows(rows)
    assert len(scoped) == 2
    settles = sorted(r["settle"] for r in scoped)
    assert settles == ["sl", "tp"]
    counts = eng._settle_counts(scoped)
    assert counts["tp_hits"] == 1
    assert counts["sl_hits"] == 1
