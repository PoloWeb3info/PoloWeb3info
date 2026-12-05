"""Persistent local trade ledger (paper + bot fills)."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

_MAX_TRADES = 500


def trades_path_from_status(status_path: str | Path) -> Path:
    p = Path(status_path)
    return p.parent / "trades.json"


def _empty() -> dict[str, Any]:
    return {"trades": [], "updated_at": 0.0}


def read_ledger(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        return _empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return _empty()
    if not isinstance(data, dict):
        return _empty()
    trades = data.get("trades")
    if not isinstance(trades, list):
        trades = []
    return {"trades": trades, "updated_at": float(data.get("updated_at") or 0)}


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


def append_trade(
    path: str | Path,
    *,
    symbol: str,
    side: str,
    price: float,
    amount: float,
    fee: float = 0.0,
    fee_asset: str = "USDT",
    order_id: str = "",
    source: str = "paper",
    strategy: str = "grid",
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Prepend a trade (newest first). Caps ledger size."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    ledger = read_ledger(path)
    notional = float(price) * float(amount)
    trade: dict[str, Any] = {
        "id": order_id or f"local-{int(time.time() * 1000)}-{side}",
        "ts": time.time(),
        "symbol": symbol,
        "side": side.lower(),
        "price": float(price),
        "amount": float(amount),
        "notional": notional,
        "fee": float(fee),
        "fee_asset": fee_asset,
        "source": source,
        "strategy": strategy,
        "simulated": source.startswith("paper") or source == "volume_gen_paper",
    }
    if extra:
        trade.update(extra)
    trades = [trade, *[t for t in ledger["trades"] if isinstance(t, dict)]]
    trades = trades[:_MAX_TRADES]
    payload = {"updated_at": time.time(), "trades": trades, "summary": summarize(trades)}
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    tmp.replace(path)
    return trade


def list_trades(path: str | Path, *, limit: int = 100) -> dict[str, Any]:
    ledger = read_ledger(path)
    trades = [t for t in ledger["trades"] if isinstance(t, dict)][: max(1, min(limit, 500))]
    return {
        "source": "local",
        "count": len(trades),
        "trades": trades,
        "summary": summarize(trades),
        "updated_at": ledger.get("updated_at"),
    }
