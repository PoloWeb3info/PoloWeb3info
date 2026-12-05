"""Read local bot trade ledger (written by binance_spot_grid.trades)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def summarize(trades: list[dict[str, Any]]) -> dict[str, Any]:
    buys = sells = 0
    volume_quote = 0.0
    fees = 0.0
    by_fee_asset: dict[str, float] = {}
    for t in trades:
        side = str(t.get("side") or "").lower()
        if side == "buy":
            buys += 1
        elif side == "sell":
            sells += 1
        try:
            notional = float(t.get("notional") or 0)
        except (TypeError, ValueError):
            notional = 0.0
        if notional <= 0:
            try:
                notional = float(t.get("price") or 0) * float(t.get("amount") or 0)
            except (TypeError, ValueError):
                notional = 0.0
        volume_quote += notional
        try:
            fee = float(t.get("fee") or 0)
        except (TypeError, ValueError):
            fee = 0.0
        fees += fee
        asset = str(t.get("fee_asset") or "USDT")
        by_fee_asset[asset] = by_fee_asset.get(asset, 0.0) + fee
    last = trades[0] if trades else None
    return {
        "count": len(trades),
        "buys": buys,
        "sells": sells,
        "volume_quote": volume_quote,
        "fees_total": fees,
        "fees_by_asset": by_fee_asset,
        "last_trade": last,
    }


def list_trades(path: str | Path, *, limit: int = 100) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return {
            "source": "local",
            "count": 0,
            "trades": [],
            "summary": summarize([]),
            "updated_at": None,
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "source": "local",
            "count": 0,
            "trades": [],
            "summary": summarize([]),
            "updated_at": None,
        }
    trades = [t for t in (data.get("trades") or []) if isinstance(t, dict)]
    trades = trades[: max(1, min(limit, 500))]
    return {
        "source": "local",
        "count": len(trades),
        "trades": trades,
        "summary": summarize(trades),
        "updated_at": data.get("updated_at"),
    }
