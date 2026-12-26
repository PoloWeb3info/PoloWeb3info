"""Step 6 acceptance: paper fills, mandatory algo SL/TP, expectancy journal."""

from __future__ import annotations

import json
from pathlib import Path

from futures_ai_bot.analysis import SoftContext, compute_regression_trend, decide_trade
from futures_ai_bot.config.settings import FuturesSettings
from futures_ai_bot.execution import PaperBroker
from futures_ai_bot.journal import TradeJournal, compute_metrics
from futures_ai_bot.risk import AccountRiskState
from futures_ai_bot.structure import summarize_mtf_structure

FIXTURES = Path(__file__).parent / "fixtures"


def _bull_rows():
    return json.loads((FIXTURES / "structure_bullish_bos.json").read_text(encoding="utf-8"))["candles"]


def _bull_mtf():
    rows = _bull_rows()
    return summarize_mtf_structure(
        direction_candles=rows,
        confirmation_candles=rows,
        pivot_n=2,
        break_mode="close",
    )


def test_paper_open_requires_sl_and_lists_algo_orders() -> None:
    # SL-only path: fixed TP off — hold until opposite signal
    settings = FuturesSettings(use_fixed_take_profit=False)
    broker = PaperBroker(
        settings=settings,
        state=AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=100, equity_usdt=100),
    )
    opened = broker.open_entry(symbol="BTCUSDT", side="BUY", mark_price=50_000.0, structure_type="bos_cont", score=88)
    assert opened["ok"] is True
    pos = opened["position"]
    assert pos["stop_loss"] is not None
    assert pos["stop_loss"]["order_type"] == "STOP_MARKET"
    assert pos["stop_loss"]["algo_type"] == "CONDITIONAL"
    assert pos["stop_loss"]["trigger_price"] < 50_000.0
    assert pos.get("take_profit") is None
    algos = broker.open_algo_orders()
    assert any(a["order_type"] == "STOP_MARKET" for a in algos)
    assert not any(a["order_type"] == "TAKE_PROFIT_MARKET" for a in algos)
    # Happy path: every open position is protected (SL)
    assert all(p.protected for p in broker.open_positions.values())
    # Price through a would-be TP must NOT close when fixed TP is off
    still = broker.on_mark_price("BTCUSDT", 50_000.0 * 1.05)
    assert still == []
    assert "pos-" in next(iter(broker.open_positions))


def test_naked_position_impossible_via_public_api() -> None:
    """There is no broker API to open without attaching SL first."""
    broker = PaperBroker(
        settings=FuturesSettings(),
        state=AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=100, equity_usdt=100),
    )
    opened = broker.open_entry(symbol="ETHUSDT", side="SELL", mark_price=3_000.0, require_tp=False)
    assert opened["ok"] is True
    pos_id = opened["position"]["position_id"]
    assert broker.open_positions[pos_id].protected is True
    assert broker.open_positions[pos_id].stop_loss is not None


def test_sl_and_tp_triggers_close_and_journal_metrics(tmp_path: Path) -> None:
    settings = FuturesSettings(stop_loss_pct=1.0, take_profit_pct=1.5, use_fixed_take_profit=True)
    broker = PaperBroker(
        settings=settings,
        state=AccountRiskState(
            wallet_balance_usdt=100,
            available_balance_usdt=100,
            equity_usdt=100,
            peak_equity_usdt=100,
        ),
        taker_fee_rate=0.0004,
    )
    journal = TradeJournal(path=tmp_path / "trades.jsonl", starting_equity=100.0)

    o1 = broker.open_entry(symbol="BTCUSDT", side="BUY", mark_price=100.0, structure_type="bos_cont", score=90)
    assert o1["ok"]
    # Hit TP (+1.5%)
    closed = broker.on_mark_price("BTCUSDT", 101.5)
    assert len(closed) == 1
    assert closed[0].exit_reason == "tp"
    journal.extend_from_broker_closed(closed)

    o2 = broker.open_entry(symbol="BTCUSDT", side="BUY", mark_price=100.0, structure_type="choch_shift", score=82)
    assert o2["ok"]
    closed2 = broker.on_mark_price("BTCUSDT", 99.0)  # -1% SL
    assert len(closed2) == 1
    assert closed2[0].exit_reason == "sl"
    journal.extend_from_broker_closed(closed2)

    metrics = journal.metrics()
    assert metrics.trades == 2
    assert abs(metrics.fee_net_pnl - sum(t.net_pnl_usdt for t in journal.trades)) < 1e-9
    assert "bos_cont" in metrics.by_structure
    assert "choch_shift" in metrics.by_structure
    assert metrics.max_drawdown_pct >= 0
    # Expectancy/PF defined (not a profit claim)
    assert isinstance(metrics.expectancy, float)
    dump = journal.as_dict()
    assert "No profitability promise" in dump["honesty"] or "not a profitability promise" in dump["honesty"]
    assert (tmp_path / "trades.jsonl").is_file()


def test_end_to_end_structure_score_risk_paper() -> None:
    mtf = _bull_mtf()
    rows = [dict(c) for c in _bull_rows()]
    last = dict(rows[-1])
    px = float(last.get("close") or 0.0) or 1.0
    prev = dict(rows[-2])
    prev["close"] = px
    last["open"] = px
    last["high"] = px
    last["low"] = px * 0.55
    last["close"] = px * 0.60
    rows[-2] = prev
    rows[-1] = last
    decision = decide_trade(
        mtf,
        settings=FuturesSettings(
            require_htf_align=False,
            require_structure_align=False,
            require_triple_align=False,
            require_stochastic_confirm=False,
            require_regression_mtf_agree=False,
        ),
        soft=SoftContext(rsi=55, ema_trend="bullish", volume_ratio=1.6),
        regression=compute_regression_trend(rows, lookback=40, min_pearson_abs=0.1, hit_lookback=5),
    )
    assert decision.ok is True
    assert decision.side == "BUY"
    assert decision.reason == "regression_signal_ok"

    broker = PaperBroker(
        settings=FuturesSettings(),
        state=AccountRiskState(wallet_balance_usdt=100, available_balance_usdt=100, equity_usdt=100),
    )
    opened = broker.open_entry(
        symbol="BTCUSDT",
        side=decision.side,  # type: ignore[arg-type]
        mark_price=50_000.0,
        structure_type="bos_cont",
        score=decision.score,
    )
    assert opened["ok"] is True
    assert opened["open_algo_orders"]
    assert broker.open_positions


def test_compute_metrics_profit_factor() -> None:
    from futures_ai_bot.execution.models import ClosedTrade

    trades = [
        ClosedTrade(
            position_id="1",
            symbol="BTCUSDT",
            side="BUY",
            quantity=1,
            entry_price=100,
            exit_price=110,
            leverage=10,
            margin_usdt=3,
            notional_usdt=30,
            opened_at=1,
            closed_at=2,
            exit_reason="tp",
            gross_pnl_usdt=10,
            fees_usdt=0.1,
            funding_usdt=0,
            net_pnl_usdt=9.9,
            structure_type="bos_cont",
            win=True,
        ),
        ClosedTrade(
            position_id="2",
            symbol="BTCUSDT",
            side="BUY",
            quantity=1,
            entry_price=100,
            exit_price=95,
            leverage=10,
            margin_usdt=3,
            notional_usdt=30,
            opened_at=3,
            closed_at=4,
            exit_reason="sl",
            gross_pnl_usdt=-5,
            fees_usdt=0.1,
            funding_usdt=0,
            net_pnl_usdt=-5.1,
            structure_type="bos_cont",
            win=False,
        ),
    ]
    m = compute_metrics(trades, starting_equity=100)
    assert m.trades == 2
    assert m.profit_factor is not None and m.profit_factor > 1.0
    assert m.expectancy != 0
