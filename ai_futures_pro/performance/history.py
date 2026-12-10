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

from ai_futures_pro.performance.loss_analysis import (
    aggregate_loss_analysis,
    analyze_losing_trade,
    strategy_performance_analysis,
)
from ai_futures_pro.performance.metrics import (
    compute_performance,
    modelled_fees,
    modelled_slippage_bps,
)
from ai_futures_pro.performance.trade_outcome_learning import (
    aggregate_outcome_learning,
    analyze_trade_outcome,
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
    "loss_analysis",
    "outcome_learning",
)


def _f(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _compact_futures(rep: dict[str, Any]) -> dict[str, Any]:
    """Compact free futures intel for loss attribution (no invented values)."""
    layers = rep.get("layers") if isinstance(rep.get("layers"), dict) else {}
    fi = (
        rep.get("futures_intel")
        or layers.get("futures_intel")
        or {}
    )
    fields = (
        rep.get("futures_data")
        or layers.get("futures_data")
        or (fi.get("fields") if isinstance(fi, dict) else None)
        or {}
    )
    if not isinstance(fields, dict):
        fields = {}
    funding = fields.get("funding_rate") or fields.get("funding") or {}
    oi = fields.get("open_interest") or fields.get("oi") or {}
    cvd = fields.get("cvd") or {}
    volume = fields.get("volume") or fields.get("taker_buy_sell") or {}
    if not isinstance(funding, dict):
        funding = {"last_funding_rate": _f(funding)} if funding not in (None, "") else {}
    if not isinstance(oi, dict):
        oi = {"open_interest": _f(oi)} if oi not in (None, "") else {}
    return {
        "funding": {
            "last_funding_rate": funding.get("last_funding_rate")
            or funding.get("rate")
            or fields.get("last_funding_rate"),
            "imbalance": funding.get("imbalance"),
        },
        "open_interest": {
            "open_interest": oi.get("open_interest") or oi.get("value"),
            "direction": oi.get("direction") or fields.get("oi_direction"),
            "oi_change_pct": oi.get("oi_change_pct") or fields.get("oi_change_pct"),
        },
        "cvd": {
            "bias": (cvd.get("bias") if isinstance(cvd, dict) else None)
            or fields.get("cvd_bias"),
        },
        "volume": {
            "confirm": (volume.get("confirm") if isinstance(volume, dict) else None),
            "trend": (volume.get("trend") if isinstance(volume, dict) else None)
            or fields.get("volume_trend"),
        },
        "special_signals": rep.get("special_signals")
        or fields.get("special_signals")
        or (fi.get("special_signals") if isinstance(fi, dict) else None),
    }


def _compact_mtf(rep: dict[str, Any]) -> dict[str, Any]:
    mtf = rep.get("multi_timeframe") or {}
    classification = mtf.get("classification") if isinstance(mtf.get("classification"), dict) else {}
    biases = mtf.get("biases") if isinstance(mtf.get("biases"), dict) else {}
    frames = mtf.get("frames") if isinstance(mtf.get("frames"), dict) else {}

    def _bias(key: str, alts: tuple[str, ...]) -> str | None:
        for k in (key, *alts):
            v = biases.get(k) or frames.get(k) or mtf.get(k)
            if isinstance(v, dict):
                v = v.get("bias") or v.get("direction") or v.get("trend")
            if v:
                return str(v)
        return None

    return {
        "alignment": classification.get("alignment") or mtf.get("alignment"),
        "bias_1d": _bias("1d", ("1D", "d1", "daily")),
        "bias_4h": _bias("4h", ("4H", "h4")),
        "bias_1h": _bias("1h", ("1H", "h1")),
        "bias_15m": _bias("15m", ("15M", "m15")),
    }


def _compact_analysis(report: dict[str, Any] | None) -> dict[str, Any]:
    """Keep a reviewable snapshot without dumping full kline history."""
    rep = report or {}
    td = rep.get("trade_decision") or {}
    models = rep.get("ai_models") or rep.get("models") or {}
    smatch = rep.get("strategy_match") or {}
    candle = (
        td.get("candle_entry")
        or td.get("candle_entry_quality")
        or rep.get("candle_entry")
        or rep.get("candle_entry_quality")
        or {}
    )
    adv = td.get("advanced_entry") or rep.get("advanced_entry") or {}
    adaptive = td.get("adaptive_entry") or rep.get("adaptive_entry") or {}
    late = td.get("late_entry") or rep.get("late_entry") or {}
    regime = td.get("market_regime") or rep.get("market_regime") or {}
    drr = td.get("dynamic_rr") or rep.get("dynamic_rr") or {}
    plan = td.get("plan") or rep.get("plan") or rep.get("trade_plan") or {}
    blocks = td.get("trade_blocks") or rep.get("trade_blocks") or {}
    gate_intel = (
        td.get("gate_intelligence")
        or rep.get("gate_intelligence")
        or {}
    )
    structure = rep.get("structure") or ((rep.get("layers") or {}).get("structure") if isinstance(rep.get("layers"), dict) else {}) or {}
    tech = rep.get("technical") or ((rep.get("layers") or {}).get("technical") if isinstance(rep.get("layers"), dict) else {}) or {}
    liq = rep.get("liquidity") or ((rep.get("layers") or {}).get("liquidity") if isinstance(rep.get("layers"), dict) else {}) or {}
    atr = tech.get("atr") if isinstance(tech, dict) else None
    if atr is None:
        atr = (rep.get("atr") or (td.get("atr") if isinstance(td, dict) else None))

    # Flatten trade_blocks flags for loss engine
    block_flags: dict[str, bool] = {}
    if isinstance(blocks, dict):
        for b in blocks.get("blocks") or blocks.get("active") or []:
            if isinstance(b, dict) and b.get("id"):
                block_flags[str(b["id"])] = True
        for k, v in blocks.items():
            if isinstance(v, bool):
                block_flags[str(k)] = v

    return {
        "symbol": rep.get("symbol"),
        "decision": rep.get("decision"),
        "setup_score": rep.get("setup_score") or (td.get("setup_score")),
        "classification": td.get("classification") or td.get("output"),
        "should_trade": td.get("should_trade"),
        "risk_class": rep.get("risk_class") or td.get("risk_class"),
        "confirmations": rep.get("confirmations") or rep.get("confirmation_count"),
        "entry_reason": td.get("entry_reason") or rep.get("entry_reason"),
        "atr": atr,
        "technical": {"atr": atr, "rsi": (tech.get("rsi") if isinstance(tech, dict) else None)},
        "structure": {
            "zone": (structure.get("zone") if isinstance(structure, dict) else None)
            or rep.get("zone"),
            "event": (structure.get("event") or structure.get("bos_choch") or structure.get("last_event"))
            if isinstance(structure, dict)
            else None,
        },
        "liquidity": {
            "sweeps": list((liq.get("sweeps") or [])[:6]) if isinstance(liq, dict) else [],
        },
        "liquidity_sweep": (
            (adv.get("steps") or {}).get("2_liquidity_sweep")
            if isinstance(adv, dict)
            else None
        ),
        "candle_entry_quality": {
            "ok": candle.get("ok") if isinstance(candle, dict) else None,
            "confirm": candle.get("confirm") if isinstance(candle, dict) else None,
            "gates": candle.get("gates") if isinstance(candle, dict) else None,
            "reason": candle.get("reason") if isinstance(candle, dict) else None,
        },
        "advanced_entry": {
            "ok": adv.get("ok") if isinstance(adv, dict) else None,
            "gates": adv.get("gates") if isinstance(adv, dict) else None,
            "regime": (
                ((adv.get("steps") or {}).get("1_market_regime") or {}).get("regime")
                if isinstance(adv, dict)
                else None
            ),
            "steps": {
                "1_pullback": (
                    (adv.get("steps") or {}).get("1_pullback")
                    or (adv.get("steps") or {}).get("pullback")
                    if isinstance(adv, dict)
                    else None
                ),
                "2_liquidity_sweep": (
                    (adv.get("steps") or {}).get("2_liquidity_sweep")
                    if isinstance(adv, dict)
                    else None
                ),
                "5_entry_quality": (
                    (adv.get("steps") or {}).get("5_entry_quality")
                    if isinstance(adv, dict)
                    else None
                ),
            }
            if isinstance(adv, dict)
            else None,
            "failed_step": adv.get("failed_step") if isinstance(adv, dict) else None,
        },
        "adaptive_entry": {
            "family": adaptive.get("family") if isinstance(adaptive, dict) else None,
            "ok": adaptive.get("ok") if isinstance(adaptive, dict) else None,
            "profile": adaptive.get("profile") if isinstance(adaptive, dict) else None,
        }
        if isinstance(adaptive, dict) and adaptive
        else None,
        "late_entry": {
            "late": late.get("late") if isinstance(late, dict) else None,
            "status": late.get("status") if isinstance(late, dict) else None,
            "primary": late.get("primary") if isinstance(late, dict) else None,
            "extension": late.get("extension") if isinstance(late, dict) else None,
            "missed_entry": late.get("missed_entry") if isinstance(late, dict) else None,
        }
        if isinstance(late, dict) and late
        else None,
        "market_regime": {
            "regime": regime.get("regime") if isinstance(regime, dict) else None,
            "family": regime.get("family") if isinstance(regime, dict) else None,
            "action": regime.get("action") if isinstance(regime, dict) else None,
        }
        if isinstance(regime, dict) and regime
        else None,
        "dynamic_rr": {
            "gross_rr": drr.get("gross_rr") if isinstance(drr, dict) else None,
            "net_rr": drr.get("net_rr") if isinstance(drr, dict) else None,
            "take_profits": list((drr.get("take_profits") or [])[:4])
            if isinstance(drr, dict)
            else [],
        }
        if isinstance(drr, dict) and drr
        else None,
        "plan": {
            "take_profits": list((plan.get("take_profits") or [])[:4])
            if isinstance(plan, dict)
            else [],
        }
        if isinstance(plan, dict) and plan
        else None,
        "trade_blocks": block_flags,
        "multi_timeframe": _compact_mtf(rep),
        "futures": _compact_futures(rep),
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
        "gate_intelligence": {
            "engine": gate_intel.get("engine") if isinstance(gate_intel, dict) else None,
            "rule_version": gate_intel.get("rule_version")
            if isinstance(gate_intel, dict)
            else None,
            "evaluated_at": gate_intel.get("evaluated_at")
            if isinstance(gate_intel, dict)
            else None,
            "decision": gate_intel.get("decision") if isinstance(gate_intel, dict) else None,
            "side": gate_intel.get("side") if isinstance(gate_intel, dict) else None,
            "setup_score": gate_intel.get("setup_score")
            if isinstance(gate_intel, dict)
            else None,
            "blocking_gate": gate_intel.get("blocking_gate")
            if isinstance(gate_intel, dict)
            else None,
            "blocking_source": gate_intel.get("blocking_source")
            if isinstance(gate_intel, dict)
            else None,
            "final_message": gate_intel.get("final_message")
            if isinstance(gate_intel, dict)
            else None,
            "board": list((gate_intel.get("board") or [])[:12])
            if isinstance(gate_intel, dict)
            else [],
            "gates": list((gate_intel.get("gates") or [])[:12])
            if isinstance(gate_intel, dict)
            else [],
        }
        if isinstance(gate_intel, dict) and gate_intel
        else None,
        "note": (
            "Compact analysis snapshot for trade review + outcome learning + "
            "gate intelligence — Model Probability ≠ live prediction"
        ),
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
        exit_context: dict[str, Any] | None = None,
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
            # Trade Outcome Learning — every closed trade (win / loss / flat)
            learning = analyze_trade_outcome(
                row,
                all_trades=list(self.trades),
                exit_context=exit_context,
            )
            row["outcome_learning"] = learning
            # Loss Analysis Engine — losing trades (enriched via outcome learning)
            if row["trade_outcome"] == "loss":
                la = learning.get("loss_analysis") if isinstance(learning, dict) else None
                row["loss_analysis"] = (
                    la
                    if isinstance(la, dict) and la.get("applicable")
                    else analyze_losing_trade(
                        row,
                        all_trades=list(self.trades),
                        exit_context=exit_context,
                    )
                )
            else:
                row["loss_analysis"] = {
                    "ok": True,
                    "applicable": False,
                    "reason": "not_a_losing_trade",
                }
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
            spa = strategy_performance_analysis(
                self.trades, start_equity=self.start_equity
            )
            loss_eng = aggregate_loss_analysis(self.trades)
            outcome_eng = aggregate_outcome_learning(self.trades)
            # Compact table for UI
            table = []
            for t in trades:
                la = t.get("loss_analysis") if isinstance(t.get("loss_analysis"), dict) else {}
                ol = (
                    t.get("outcome_learning")
                    if isinstance(t.get("outcome_learning"), dict)
                    else {}
                )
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
                        "close_reason": t.get("close_reason"),
                        "loss_primary_cause": la.get("primary_cause") if la.get("applicable") else None,
                        "loss_primary_label": la.get("primary_label") if la.get("applicable") else None,
                        "loss_flagged_ids": la.get("flagged_ids") if la.get("applicable") else None,
                        "outcome_primary_lesson": ol.get("primary_lesson")
                        if ol.get("applicable")
                        else None,
                        "outcome_primary_label": ol.get("primary_label")
                        if ol.get("applicable")
                        else None,
                        "outcome_flagged_ids": ol.get("flagged_ids")
                        if ol.get("applicable")
                        else None,
                    }
                )
            # Strategy Performance priority: Net Profit → PF → Expectancy → Max DD
            # (Win Rate is secondary — still listed after)
            metrics_table = [
                {
                    "key": "net_profit",
                    "label": "Net Profit",
                    "value": perf.get("net_pnl"),
                    "unit": "USDT",
                    "priority": True,
                },
                {
                    "key": "profit_factor",
                    "label": "Profit Factor",
                    "value": perf["profit_factor"]["value"],
                    "unit": "x",
                    "priority": True,
                },
                {
                    "key": "expectancy",
                    "label": "Expectancy",
                    "value": perf["expectancy"]["value"],
                    "unit": "USDT/trade",
                    "priority": True,
                },
                {
                    "key": "maximum_drawdown",
                    "label": "Maximum Drawdown",
                    "value": perf["maximum_drawdown"]["maximum_drawdown_pct"],
                    "unit": "%",
                    "priority": True,
                },
                {
                    "key": "win_rate",
                    "label": "Win Rate (secondary)",
                    "value": perf["win_rate"]["value_pct"],
                    "unit": "%",
                    "priority": False,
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
                    "value": len(spa.get("strategy_rows") or []),
                    "unit": "strategies",
                },
                {
                    "key": "loss_causes_reviewed",
                    "label": "Losses Reviewed",
                    "value": loss_eng.get("loss_count"),
                    "unit": "trades",
                },
                {
                    "key": "outcome_lessons_reviewed",
                    "label": "Outcome Lessons Reviewed",
                    "value": outcome_eng.get("reviewed"),
                    "unit": "closes",
                },
            ]
            strategy_wise = spa.get("strategy_rows") or perf["strategy_wise_performance"]["rows"]
            # Attach anti-mutation flags onto every strategy row (proposal only)
            strategy_wise = [
                {
                    **r,
                    "auto_apply": False,
                    "auto_mutation_allowed": False,
                    "requires_backtest_and_paper": True,
                    "proposal_only": True,
                }
                for r in strategy_wise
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
                "strategy_wise": strategy_wise,
                "strategy_performance_analysis": spa,
                "loss_analysis_engine": loss_eng,
                "trade_outcome_learning": outcome_eng,
                "strategy_loss_ranking": outcome_eng.get("strategy_loss_ranking"),
                "note": (
                    "Trade History · Trade Outcome Learning · Loss Analysis · "
                    "Strategy Performance (Net Profit / PF / Expectancy / Max DD) — "
                    "not a profitability promise. Fees/slippage modelled on paper. "
                    "Lessons never auto-change strategy or thresholds."
                ),
                "auto_mutation_allowed": False,
                "mutation_rule": "new_versions_require_backtest_and_paper_first",
                "profitability_promised": False,
                "hidden_from_admin": False,
                "fills_invented": False,
                "rule": "history_supports_strategy_review_proposals_only",
            }
