"""Local trade ledger persistence + summarize."""

from __future__ import annotations

from pathlib import Path

from binance_spot_grid.trades import append_trade, list_trades, summarize
from control_panel.trade_ledger import list_trades as panel_list
from control_panel.trade_ledger import summarize as panel_summarize


def test_append_and_list(tmp_path: Path) -> None:
    path = tmp_path / "trades.json"
    t1 = append_trade(
        path,
        symbol="BTC/USDT",
        side="buy",
        price=50000,
        amount=0.001,
        fee=0.05,
        order_id="p1",
        source="paper",
        strategy="grid",
    )
    assert t1["notional"] == 50.0
    append_trade(
        path,
        symbol="BTC/USDT",
        side="sell",
        price=50100,
        amount=0.001,
        fee=0.05,
        order_id="p2",
        source="paper",
        strategy="grid",
    )
    data = list_trades(path, limit=10)
    assert data["count"] == 2
    assert data["trades"][0]["side"] == "sell"  # newest first
    s = data["summary"]
    assert s["buys"] == 1 and s["sells"] == 1
    assert s["fees_total"] == 0.1
    # panel reader agrees
    pdata = panel_list(path, limit=10)
    assert pdata["count"] == 2
    assert panel_summarize(pdata["trades"])["volume_quote"] == s["volume_quote"]


def test_summarize_empty() -> None:
    s = summarize([])
    assert s["count"] == 0
    assert s["last_trade"] is None
