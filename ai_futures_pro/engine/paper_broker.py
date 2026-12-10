"""Paper broker — no live orders. Trading enabled flag hard-blocks live."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class PaperPosition:
    id: str
    symbol: str
    side: str
    qty: float
    entry: float
    stop: float
    tps: list[dict]
    opened_at: float
    status: str = "open"
    realized_pnl: float = 0.0
    initial_qty: float = 0.0
    multi_tp: dict[str, Any] | None = None
    stop_mgmt: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if not self.initial_qty:
            self.initial_qty = self.qty


@dataclass
class PaperBroker:
    capital: float
    trading_enabled: bool = False
    paper_mode: bool = True
    position_mode: str = "ONE_WAY"
    leverage: float = 5.0
    positions: list[PaperPosition] = field(default_factory=list)
    open_orders: list[dict[str, Any]] = field(default_factory=list)
    journal: list[dict[str, Any]] = field(default_factory=list)
    pnl_ledger: list[dict[str, Any]] = field(default_factory=list)

    def snapshot(self) -> dict[str, Any]:
        return {
            "capital": self.capital,
            "paper_mode": self.paper_mode,
            "trading_enabled": self.trading_enabled,
            "position_mode": self.position_mode,
            "leverage": self.leverage,
            "available_margin": self.available_margin(),
            "used_margin": round(max(0.0, float(self.capital) - self.available_margin()), 4),
            "open_positions": [asdict(p) for p in self.positions if p.status == "open"],
            "open_orders": list(self.open_orders),
            "pnl_ledger_tail": self.pnl_ledger[-50:],
            "journal_tail": self.journal[-20:],
        }

    def record_realized_pnl(
        self,
        *,
        pnl: float,
        symbol: str | None = None,
        position_id: str | None = None,
        reason: str = "close",
    ) -> None:
        row = {
            "ts": time.time(),
            "pnl": float(pnl),
            "symbol": symbol,
            "position_id": position_id,
            "reason": reason,
        }
        self.pnl_ledger.append(row)
        self.capital = round(float(self.capital) + float(pnl), 6)
        self.journal.append({"event": "realized_pnl", **row})

    def available_margin(self) -> float:
        used = 0.0
        lev = max(1.0, float(self.leverage or 1.0))
        for p in self.positions:
            if p.status != "open":
                continue
            used += abs(p.qty * p.entry) / lev
        return max(0.0, float(self.capital) - used)

    def open_positions_dicts(self) -> list[dict[str, Any]]:
        return [asdict(p) for p in self.positions if p.status == "open"]

    def replace_open_positions(self, rows: list[dict[str, Any]]) -> None:
        """Replace in-memory open positions from exchange/recovery snapshot."""
        kept_closed = [p for p in self.positions if p.status != "open"]
        rebuilt: list[PaperPosition] = []
        for r in rows:
            rebuilt.append(
                PaperPosition(
                    id=str(r.get("id") or uuid.uuid4().hex[:8]),
                    symbol=str(r.get("symbol") or ""),
                    side=str(r.get("side") or "LONG"),
                    qty=float(r.get("qty") or 0),
                    entry=float(r.get("entry") or 0),
                    stop=float(r.get("stop") or 0),
                    tps=list(r.get("tps") or []),
                    opened_at=float(r.get("opened_at") or time.time()),
                    status="open",
                    realized_pnl=float(r.get("realized_pnl") or 0),
                    initial_qty=float(r.get("initial_qty") or r.get("qty") or 0),
                    multi_tp=r.get("multi_tp"),
                    stop_mgmt=r.get("stop_mgmt"),
                )
            )
        self.positions = kept_closed + rebuilt
        self.journal.append(
            {
                "event": "recovery_replace_positions",
                "count": len(rebuilt),
                "ids": [p.id for p in rebuilt],
            }
        )

    def replace_open_orders(self, orders: list[dict[str, Any]]) -> None:
        self.open_orders = list(orders)
        self.journal.append(
            {"event": "recovery_replace_orders", "count": len(self.open_orders)}
        )

    def working_orders(self, symbol: str | None = None) -> list[dict[str, Any]]:
        out = []
        for o in self.open_orders:
            st = str(o.get("status") or "NEW").upper()
            if st not in {"NEW", "PARTIALLY_FILLED", "PENDING", "WORKING"}:
                continue
            if symbol and str(o.get("symbol") or "").upper() != symbol.upper():
                continue
            out.append(o)
        return out

    def open_paper(
        self,
        symbol: str,
        side: str,
        entry: float,
        stop: float,
        tps: list[dict],
        notional: float = 25.0,
        qty: float | None = None,
        multi_tp: dict[str, Any] | None = None,
        stop_mgmt: dict[str, Any] | None = None,
        *,
        confirm: bool = True,
    ) -> dict[str, Any]:
        if self.trading_enabled and not self.paper_mode:
            return {
                "ok": False,
                "error": "live_blocked_until_phase8",
                "confirmation": {"confirmed": False, "error": "live_blocked"},
            }
        if not self.paper_mode:
            return {
                "ok": False,
                "error": "paper_mode_required",
                "confirmation": {"confirmed": False, "error": "paper_mode_required"},
            }
        fill_qty = float(qty) if qty is not None else (notional / entry if entry else 0.0)
        order_id = f"paper-{uuid.uuid4().hex[:12]}"
        if not confirm:
            # Submitted but not confirmed — caller must not treat as success
            pending = {
                "order_id": order_id,
                "symbol": symbol,
                "side": side,
                "price": entry,
                "qty": fill_qty,
                "status": "PENDING",
            }
            self.open_orders.append(pending)
            self.journal.append({"event": "paper_submit_unconfirmed", "order": pending})
            return {
                "ok": False,
                "error": "awaiting_exchange_confirmation",
                "confirmation": {
                    "confirmed": False,
                    "order_id": order_id,
                    "status": "PENDING",
                },
            }
        pos = PaperPosition(
            id=str(uuid.uuid4())[:8],
            symbol=symbol,
            side=side,
            qty=fill_qty,
            entry=entry,
            stop=stop,
            tps=tps,
            opened_at=time.time(),
            initial_qty=fill_qty,
            multi_tp=multi_tp,
            stop_mgmt=stop_mgmt,
        )
        self.positions.append(pos)
        confirmation = {
            "confirmed": True,
            "order_id": order_id,
            "orderId": order_id,
            "status": "FILLED",
            "symbol": symbol,
            "side": side,
            "price": entry,
            "qty": fill_qty,
            "source": "paper_exchange_simulator",
        }
        rec = {
            "event": "paper_open",
            "position": asdict(pos),
            "confirmation": confirmation,
        }
        self.journal.append(rec)
        return {
            "ok": True,
            "position": asdict(pos),
            "confirmation": confirmation,
        }

    def apply_partial_close(
        self,
        position_id: str,
        *,
        closed_qty: float,
        fill_price: float,
        realized_pnl_delta: float,
        new_stop: float | None = None,
        multi_tp: dict[str, Any] | None = None,
        stop_mgmt: dict[str, Any] | None = None,
        close_all: bool = False,
    ) -> dict[str, Any]:
        pos = next((p for p in self.positions if p.id == position_id), None)
        if pos is None:
            return {"ok": False, "error": "position_not_found"}
        if pos.status != "open":
            return {"ok": False, "error": "position_not_open"}

        pos.qty = max(0.0, pos.qty - float(closed_qty))
        pos.realized_pnl = round(pos.realized_pnl + float(realized_pnl_delta), 6)
        if abs(float(realized_pnl_delta)) > 0:
            self.record_realized_pnl(
                pnl=float(realized_pnl_delta),
                symbol=pos.symbol,
                position_id=pos.id,
                reason="partial_close" if not close_all else "close",
            )
            # record_realized_pnl already added to capital — avoid double-count if called
            # only once here. Capital adjustment lives solely in record_realized_pnl.
        if new_stop is not None:
            pos.stop = float(new_stop)
        if multi_tp is not None:
            pos.multi_tp = multi_tp
            # Keep tps list in sync with multi_tp targets for UI
            pos.tps = [
                {
                    "label": t.get("label"),
                    "price": t.get("price"),
                    "close_pct": t.get("exit_pct"),
                    "status": t.get("status"),
                }
                for t in (multi_tp.get("targets") or [])
            ]
        if stop_mgmt is not None:
            pos.stop_mgmt = stop_mgmt
            if stop_mgmt.get("effective_stop") is not None and new_stop is None:
                pos.stop = float(stop_mgmt["effective_stop"])
        if close_all or pos.qty <= 1e-12:
            pos.qty = 0.0
            pos.status = "closed"
        rec = {
            "event": "paper_partial_close" if pos.status == "open" else "paper_close",
            "position_id": pos.id,
            "closed_qty": closed_qty,
            "fill_price": fill_price,
            "realized_pnl_delta": realized_pnl_delta,
            "realized_pnl": pos.realized_pnl,
            "remaining_qty": pos.qty,
            "stop": pos.stop,
            "status": pos.status,
        }
        self.journal.append(rec)
        return {"ok": True, "position": asdict(pos), "journal": rec}

    def modify_sl_tp(
        self,
        position_id: str,
        *,
        stop: float | None = None,
        take_profits: list[dict[str, Any]] | None = None,
        stop_mgmt: dict[str, Any] | None = None,
        multi_tp: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Update protective SL and/or TP ladder on an open paper position."""
        pos = next((p for p in self.positions if p.id == position_id), None)
        if pos is None:
            return {"ok": False, "error": "position_not_found"}
        if pos.status != "open":
            return {"ok": False, "error": "position_not_open"}
        if stop is not None:
            pos.stop = float(stop)
        if stop_mgmt is not None:
            pos.stop_mgmt = stop_mgmt
            if stop_mgmt.get("effective_stop") is not None and stop is None:
                pos.stop = float(stop_mgmt["effective_stop"])
        if multi_tp is not None:
            pos.multi_tp = multi_tp
            pos.tps = [
                {
                    "label": t.get("label"),
                    "price": t.get("price"),
                    "close_pct": t.get("exit_pct") or t.get("close_pct"),
                    "status": t.get("status") or "pending",
                }
                for t in (multi_tp.get("targets") or [])
            ]
        elif take_profits is not None:
            pos.tps = [
                {
                    "label": t.get("label") or f"TP{i+1}",
                    "price": float(t["price"]),
                    "close_pct": t.get("close_pct") or t.get("exit_pct"),
                    "status": t.get("status") or "pending",
                }
                for i, t in enumerate(take_profits)
                if t.get("price") is not None
            ]
            if pos.multi_tp is not None:
                mtp = dict(pos.multi_tp)
                mtp["targets"] = [
                    {
                        **(old if isinstance(old, dict) else {}),
                        "label": t["label"],
                        "price": t["price"],
                        "exit_pct": t.get("close_pct"),
                        "status": t.get("status") or "pending",
                    }
                    for t, old in zip(
                        pos.tps,
                        (pos.multi_tp.get("targets") or []) + [{}] * len(pos.tps),
                    )
                ]
                mtp["stop_loss"] = pos.stop
                pos.multi_tp = mtp
        rec = {
            "event": "paper_modify_sl_tp",
            "position_id": pos.id,
            "stop": pos.stop,
            "tps": list(pos.tps),
        }
        self.journal.append(rec)
        return {"ok": True, "position": asdict(pos), "journal": rec}
