"""Step 7.6 — Persist per-trade history for admin review.

Each closed trade stores signal time, analysis snapshot, entry/exit,
fees/funding/slippage (paper modelled where live exchange data absent),
realized PnL, strategy, AI model version, and outcome.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

from ai_futures_pro.performance.metrics import (
    compute_performance,
    modelled_fees,
    modelled_slippage_bps,
)


TRADE_HISTORY_FIELDS = (
    "signal_generation_time",
    "analysis_snapshot",
    "entry_reason",
    "entry_price",
    "sl_tp_levels",
    "exit_price",
    "fees",
    "funding",
    "slippage",
    "realized_pnl",
    "strategy_name",
    "ai_model_version",
    "trade_outcome",
)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _compact_analysis(report: dict[str, Any] | None) -> dict[str, Any]:
    """Keep a reviewable snapshot without dumping full kline history."""
    rep = report or {}
    td = rep.get("trade_decision") or {}
    models = rep.get("ai_models") or rep.get("models") or {}
    smatch = rep.get("strategy_match") or {}
    return {
        "symbol": rep.get("symbol"),
        "decision": rep.get("decision"),
        "setup_score": rep.get("setup_score") or (td.get("setup_score")),
        "classification": td.get("classification") or td.get("output"),
        "should_trade": td.get("should_trade"),
        "risk_class": rep.get("risk_class"),
        "confirmations": rep.get("confirmations") or rep.get("confirmation_count"),
        "multi_timeframe": {
            "alignment": ((rep.get("multi_timeframe") or {}).get("classification") or {}).get(
                "alignment"
            )
            or (rep.get("multi_timeframe") or {}).get("alignment"),
        },
        "strategy_match": {
            "matched": smatch.get("matched"),
            "primary": smatch.get("primary") or smatch.get("primary_strategy"),
            "tradeable_by_strategy": smatch.get("tradeable_by_strategy"),
        },
        "ai_models": {
            "engine": models.get("engine") or models.get("name"),
            "primary_raw_p": (models.get("ensemble") or models.get("primary") or {}).get(
                "raw_probability"
            )
            if isinstance(models.get("ensemble") or models.get("primary"), dict)
            else models.get("raw_probability"),
            "live_prediction": False,
        },
        "signal_cancelled": bool(rep.get("signal_cancelled")),
        "note": "Compact analysis snapshot for trade review — Model Probability ≠ live prediction",
    }


def _strategy_name(
    report: dict[str, Any] | None,
    smatch: dict[str, Any] | None = None,
    *,
    resolved_name: str | None = None,
) -> str:
    if resolved_name:
        return str(resolved_name)
    sm = smatch or (report or {}).get("strategy_match") or {}
    primary = sm.get("primary") or sm.get("primary_strategy") or sm.get("name")
    if isinstance(primary, dict):
        return str(primary.get("name") or primary.get("id") or "Unknown")
    if primary:
        return str(primary)
    matched = sm.get("matched_enabled") or sm.get("matched") or []
    if matched:
        first = matched[0]
        if isinstance(first, dict):
            return str(first.get("name") or first.get("id") or "Unknown")
        return str(first)
    return "Unassigned"


def _ai_model_version(report: dict[str, Any] | None) -> str:
    rep = report or {}
    models = rep.get("ai_models") or rep.get("models") or {}
    return str(
        models.get("engine")
        or models.get("name")
        or models.get("version")
        or "ai_model_stack_v1"
    )


def _entry_reason(report: dict[str, Any] | None) -> str:
    rep = report or {}
    td = rep.get("trade_decision") or {}
    parts = []
    if rep.get("decision"):
        parts.append(str(rep["decision"]))
    cls = td.get("classification") or td.get("output")
    if cls:
        parts.append(str(cls))
    score = rep.get("setup_score") or td.get("setup_score")
    if score is not None:
        parts.append(f"setup={score}")
    sm = rep.get("strategy_match") or {}
    if sm.get("matched"):
        parts.append(f"strategies={','.join(str(x if not isinstance(x, dict) else x.get('id') or x.get('name')) for x in sm['matched'][:3])}")
    return " · ".join(parts) or "paper_place"


class TradeHistoryStore:
    name = "trade_history_performance_v1"

    def __init__(self, data_dir: Path | None = None, *, start_equity: float = 300.0):
        self.data_dir = Path(data_dir) if data_dir else Path(".")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "trade_history.json"
        self.start_equity = float(start_equity)
        self._lock = threading.RLock()
        self.trades: list[dict[str, Any]] = []
        self._load_or_seed()

    def _load_or_seed(self) -> None:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict) and isinstance(raw.get("trades"), list):
                        self.trades = list(raw["trades"])
                        if raw.get("start_equity") is not None:
                            self.start_equity = float(raw["start_equity"])
                        return
                except (OSError, json.JSONDecodeError, TypeError, ValueError):
                    pass
            self._persist()

    def _persist(self) -> None:
        payload = {
            "engine": self.name,
            "step": "7.6",
            "updated_at": time.time(),
            "start_equity": self.start_equity,
            "trades": deepcopy(self.trades),
            "profitability_promised": False,
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.path)

    def _find(self, position_id: str) -> dict[str, Any] | None:
        for t in self.trades:
            if t.get("position_id") == position_id:
                return t
        return None

    def open_trade(
        self,
        *,
        position_id: str,
        symbol: str,
        side: str,
        entry_price: float,
        stop: float,
        take_profits: list[Any] | None,
        qty: float,
        report: dict[str, Any] | None = None,
        signal_generation_time: float | None = None,
        notional: float | None = None,
        strategy_name: str | None = None,
        ai_model_version: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            existing = self._find(position_id)
            if existing and existing.get("status") == "open":
                return existing
            smatch = (report or {}).get("strategy_match") or {}
            notional_v = float(notional) if notional is not None else abs(_f(entry_price) * _f(qty))
            entry_fees = modelled_fees(notional_v, sides=1)
            row = {
                "id": uuid.uuid4().hex[:12],
                "position_id": position_id,
                "symbol": symbol,
                "side": side,
                "status": "open",
                "signal_generation_time": float(
                    signal_generation_time
                    or (report or {}).get("signal_ts")
                    or (report or {}).get("ts")
                    or time.time()
                ),
                "opened_at": time.time(),
                "analysis_snapshot": _compact_analysis(report),
                "entry_reason": _entry_reason(report),
                "entry_price": round(_f(entry_price), 8),
                "qty": _f(qty),
                "initial_qty": _f(qty),
                "sl_tp_levels": {
                    "stop_loss": _f(stop),
                    "take_profits": list(take_profits or []),
                },
                "exit_price": None,
                "fees": entry_fees,
                "fees_modelled": True,
                "funding": 0.0,
                "funding_modelled": True,
                "funding_note": "Paper funding accrual not live-synced — recorded as 0 until feed wired",
                "slippage": 0.0,
                "slippage_bps": 0.0,
                "slippage_modelled": True,
                "realized_pnl": 0.0,
                "gross_pnl": 0.0,
                "strategy_name": _strategy_name(
                    report, smatch, resolved_name=strategy_name
                ),
                "ai_model_version": ai_model_version or _ai_model_version(report),
                "trade_outcome": "open",
                "partials": [],
                "fields": list(TRADE_HISTORY_FIELDS),
                "fills_invented": False,
                "paper_mode": True,
            }
            self.trades.append(row)
            self._persist()
            return deepcopy(row)

    def record_partial(
        self,
        *,
        position_id: str,
        exit_price: float,
        closed_qty: float,
        realized_pnl_delta: float,
        remaining_qty: float | None = None,
        reason: str = "partial",
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._find(position_id)
            if row is None:
                return None
            notional = abs(_f(exit_price) * _f(closed_qty))
            fee = modelled_fees(notional, sides=1)
            row["fees"] = round(_f(row.get("fees")) + fee, 6)
            row["gross_pnl"] = round(_f(row.get("gross_pnl")) + _f(realized_pnl_delta), 6)
            row["partials"].append(
                {
                    "ts": time.time(),
                    "exit_price": _f(exit_price),
                    "closed_qty": _f(closed_qty),
                    "realized_pnl_delta": _f(realized_pnl_delta),
                    "fee": fee,
                    "reason": reason,
                }
            )
            if remaining_qty is not None:
                row["qty"] = _f(remaining_qty)
            self._persist()
            return deepcopy(row)

    def close_trade(
        self,
        *,
        position_id: str,
        exit_price: float,
        realized_pnl_delta: float = 0.0,
        closed_qty: float | None = None,
        reason: str = "close",
        funding: float | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            row = self._find(position_id)
            if row is None:
                return None
            if row.get("status") == "closed":
                return deepcopy(row)
            qty = _f(closed_qty if closed_qty is not None else row.get("qty"))
            notional = abs(_f(exit_price) * qty)
            fee = modelled_fees(notional, sides=1)
            row["fees"] = round(_f(row.get("fees")) + fee, 6)
            if funding is not None:
                row["funding"] = round(_f(funding), 6)
            row["gross_pnl"] = round(_f(row.get("gross_pnl")) + _f(realized_pnl_delta), 6)
            # Net realized = gross − fees − funding (funding usually paid as negative)
            net = round(
                _f(row.get("gross_pnl")) - _f(row.get("fees")) - _f(row.get("funding")),
                6,
            )
            row["realized_pnl"] = net
            row["exit_price"] = round(_f(exit_price), 8)
            row["closed_at"] = time.time()
            row["status"] = "closed"
            row["qty"] = 0.0
            slip_bps = modelled_slippage_bps(
                _f(row.get("entry_price")), _f(exit_price), str(row.get("side") or "LONG")
            )
            row["slippage_bps"] = slip_bps
            row["slippage"] = round(abs(_f(exit_price) - _f(row.get("entry_price"))), 8)
            row["slippage_modelled"] = True
            if net > 1e-9:
                row["trade_outcome"] = "win"
            elif net < -1e-9:
                row["trade_outcome"] = "loss"
            else:
                row["trade_outcome"] = "breakeven"
            row["close_reason"] = reason
            row["partials"].append(
                {
                    "ts": time.time(),
                    "exit_price": _f(exit_price),
                    "closed_qty": qty,
                    "realized_pnl_delta": _f(realized_pnl_delta),
                    "fee": fee,
                    "reason": reason,
                    "final": True,
                }
            )
            self._persist()
            return deepcopy(row)

    def reconcile_flat_exchange(
        self, exchange_symbols: set[str] | list[str]
    ) -> dict[str, Any]:
        """Close local history rows still 'open' when exchange has no position.

        Does not invent PnL — marks flat reconcile at entry (0 delta) so ghost
        opens stop inflating open_count / UI loss narratives.
        """
        live = {str(s).upper() for s in (exchange_symbols or []) if s}
        closed: list[str] = []
        with self._lock:
            for row in self.trades:
                if row.get("status") != "open":
                    continue
                sym = str(row.get("symbol") or "").upper()
                if not sym or sym in live:
                    continue
                pid = str(row.get("position_id") or "")
                entry = _f(row.get("entry_price"))
                # Inline close without fees/pnl inflation
                row["exit_price"] = entry
                row["closed_at"] = time.time()
                row["status"] = "closed"
                row["qty"] = 0.0
                row["trade_outcome"] = "breakeven"
                row["close_reason"] = "exchange_flat_reconcile"
                row["fills_invented"] = False
                row.setdefault("partials", []).append(
                    {
                        "ts": time.time(),
                        "exit_price": entry,
                        "closed_qty": 0.0,
                        "realized_pnl_delta": 0.0,
                        "fee": 0.0,
                        "reason": "exchange_flat_reconcile",
                        "final": True,
                    }
                )
                closed.append(pid or sym)
            if closed:
                self._persist()
        return {"ok": True, "closed_ghosts": closed, "count": len(closed)}

    def list_trades(
        self, *, limit: int = 100, status: str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            rows = list(self.trades)
            if status:
                rows = [t for t in rows if t.get("status") == status]
            rows = sorted(
                rows,
                key=lambda t: float(t.get("closed_at") or t.get("opened_at") or 0),
                reverse=True,
            )
            return deepcopy(rows[: max(1, int(limit))])

    def snapshot(self, *, limit: int = 50) -> dict[str, Any]:
        with self._lock:
            trades = self.list_trades(limit=limit)
            closed = [t for t in self.trades if t.get("status") == "closed"]
            open_n = sum(1 for t in self.trades if t.get("status") == "open")
            perf = compute_performance(self.trades, start_equity=self.start_equity)
            # Compact table for UI
            table = []
            for t in trades:
                table.append(
                    {
                        "id": t.get("id"),
                        "position_id": t.get("position_id"),
                        "symbol": t.get("symbol"),
                        "side": t.get("side"),
                        "status": t.get("status"),
                        "signal_generation_time": t.get("signal_generation_time"),
                        "entry_price": t.get("entry_price"),
                        "exit_price": t.get("exit_price"),
                        "sl": (t.get("sl_tp_levels") or {}).get("stop_loss"),
                        "fees": t.get("fees"),
                        "funding": t.get("funding"),
                        "slippage_bps": t.get("slippage_bps"),
                        "realized_pnl": t.get("realized_pnl")
                        if t.get("status") == "closed"
                        else t.get("gross_pnl"),
                        "strategy_name": t.get("strategy_name"),
                        "ai_model_version": t.get("ai_model_version"),
                        "trade_outcome": t.get("trade_outcome"),
                        "entry_reason": t.get("entry_reason"),
                    }
                )
            metrics_table = [
                {
                    "key": "win_rate",
                    "label": "Win Rate",
                    "value": perf["win_rate"]["value_pct"],
                    "unit": "%",
                },
                {
                    "key": "profit_factor",
                    "label": "Profit Factor",
                    "value": perf["profit_factor"]["value"],
                    "unit": "x",
                },
                {
                    "key": "average_win",
                    "label": "Average Win",
                    "value": perf["average_win"]["value"],
                    "unit": "USDT",
                },
                {
                    "key": "average_loss",
                    "label": "Average Loss",
                    "value": perf["average_loss"]["value"],
                    "unit": "USDT",
                },
                {
                    "key": "expectancy",
                    "label": "Expectancy",
                    "value": perf["expectancy"]["value"],
                    "unit": "USDT/trade",
                },
                {
                    "key": "maximum_drawdown",
                    "label": "Maximum Drawdown",
                    "value": perf["maximum_drawdown"]["maximum_drawdown_pct"],
                    "unit": "%",
                },
                {
                    "key": "sharpe_ratio",
                    "label": "Sharpe Ratio",
                    "value": perf["sharpe_ratio"]["value"],
                    "unit": "ratio",
                },
                {
                    "key": "sortino_ratio",
                    "label": "Sortino Ratio",
                    "value": perf["sortino_ratio"]["value"],
                    "unit": "ratio",
                },
                {
                    "key": "consecutive_wins_losses",
                    "label": "Consecutive Wins/Losses",
                    "value": (
                        f"W{perf['consecutive_wins_losses']['max_consecutive_wins']}"
                        f"/L{perf['consecutive_wins_losses']['max_consecutive_losses']}"
                    ),
                    "unit": "max streak",
                },
                {
                    "key": "strategy_wise_performance",
                    "label": "Strategy-wise Performance",
                    "value": len(perf["strategy_wise_performance"]["rows"]),
                    "unit": "strategies",
                },
            ]
            return {
                "ok": True,
                "phase": 7,
                "step": "7.6",
                "engine": self.name,
                "product": "AI Expert Futures Trading System",
                "fields": list(TRADE_HISTORY_FIELDS),
                "metric_fields": list(perf["fields"]),
                "trades": trades,
                "table": table,
                "closed_count": len(closed),
                "open_count": open_n,
                "performance": perf,
                "metrics_table": metrics_table,
                "strategy_wise": perf["strategy_wise_performance"]["rows"],
                "note": (
                    "Trade History & Performance — see which strategies work in paper; "
                    "not a profitability promise. Fees/slippage modelled on paper."
                ),
                "profitability_promised": False,
                "hidden_from_admin": False,
                "fills_invented": False,
                "rule": "history_supports_strategy_keep_or_disable_decisions",
            }
