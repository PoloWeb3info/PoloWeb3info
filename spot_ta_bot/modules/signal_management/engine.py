"""PRD §15 — Signal Management ledger, decision inspect, audited mutations."""

from __future__ import annotations

import time
from typing import Any

from spot_ta_bot.modules.signal_management.config import (
    DISPLAY_FIELDS,
    EXECUTED_OR_TERMINAL,
    POST_EXECUTION_LOCKED,
    SIGNAL_STATUSES,
    SignalManagementConfig,
)
from spot_ta_bot.modules.signal_management.store import (
    append_audit,
    load_audit,
    load_records,
    save_records,
)

CORE_IMMUTABLE_FIELDS: tuple[str, ...] = (
    "signal_id",
    "symbol",
    "strategy",
    "direction",
    "timeframe",
    "signal_score",
    "regression_direction",
    "regression_slope",
    "rsi",
    "ema_status",
    "macd_status",
    "volume_status",
    "market_structure",
    "expected_entry",
    "expected_stop_loss",
    "expected_take_profit",
    "expected_net_reward",
    "signal_created_time",
    "decision",
)


def _ema_status(ind: dict[str, Any]) -> str:
    vals = ind.get("values") or ind
    ema_fast = vals.get("ema_fast") or vals.get("ema_9") or vals.get("ema_short")
    ema_slow = vals.get("ema_slow") or vals.get("ema_21") or vals.get("ema_long")
    trend = vals.get("ema_trend") or ind.get("ema_trend")
    if trend:
        return str(trend)
    try:
        if ema_fast is None or ema_slow is None:
            return "unknown"
        return "bullish" if float(ema_fast) >= float(ema_slow) else "bearish"
    except (TypeError, ValueError):
        return "unknown"


def _macd_status(ind: dict[str, Any]) -> str:
    vals = ind.get("values") or ind
    hist = vals.get("macd_hist") or vals.get("macd_histogram")
    macd = vals.get("macd")
    signal = vals.get("macd_signal")
    try:
        if hist is not None:
            h = float(hist)
            if h > 0:
                return "bullish"
            if h < 0:
                return "bearish"
            return "flat"
        if macd is not None and signal is not None:
            return "bullish" if float(macd) >= float(signal) else "bearish"
    except (TypeError, ValueError):
        pass
    return "unknown"


def _volume_status(market: dict[str, Any], ind: dict[str, Any]) -> str:
    vol = (market.get("volume") or {}) if isinstance(market, dict) else {}
    ratio = vol.get("relative_volume") or vol.get("volume_ratio") or (ind.get("values") or {}).get("volume_ratio")
    try:
        if ratio is not None:
            r = float(ratio)
            if r >= 1.5:
                return "high"
            if r >= 0.8:
                return "normal"
            return "low"
    except (TypeError, ValueError):
        pass
    note = vol.get("note") or vol.get("status")
    return str(note) if note else "unknown"


def _market_structure_label(market: dict[str, Any], scored: dict[str, Any]) -> str:
    ms = market.get("market_structure_trend") or (market.get("structure") or {}).get("trend")
    if not ms and isinstance(scored.get("market"), dict):
        ms = (scored.get("market") or {}).get("structure")
    return str(ms or "unknown")


def _regression_bits(reg: dict[str, Any]) -> tuple[str, float | None]:
    direction = (
        reg.get("classification")
        or reg.get("trend")
        or (reg.get("trendline") or {}).get("direction")
        or "unknown"
    )
    slope = reg.get("slope")
    if slope is None:
        slope = (reg.get("trendline") or {}).get("slope")
    if slope is None:
        slope = (reg.get("regression_line") or {}).get("slope")
    try:
        slope_f = float(slope) if slope is not None else None
    except (TypeError, ValueError):
        slope_f = None
    return str(direction), slope_f


def _derive_status(
    *,
    scored: dict[str, Any],
    exec_result: dict[str, Any] | None,
    existing: dict[str, Any] | None,
) -> str:
    existing_status = (existing or {}).get("signal_status")
    if existing_status in POST_EXECUTION_LOCKED:
        return str(existing_status)
    if existing_status in {"Cancelled", "Expired"}:
        return str(existing_status)

    if exec_result and exec_result.get("executed"):
        return "Paper Executed"

    action = str(scored.get("action") or "").lower()
    allow = bool(scored.get("allow_trade"))
    executable = bool(scored.get("executable_buy_candidate"))
    mandatory = scored.get("mandatory_conditions") or {}
    classification = str(scored.get("classification") or "").lower()

    if action == "buy" and (executable or (allow and mandatory.get("all_passed"))):
        return "Qualified"
    if classification in {"reject", "rejected"} or (
        action in {"hold", "sell"} and scored.get("reasons") and not allow
    ):
        failed = mandatory.get("failed") or []
        if failed or "mandatory_conditions_failed" in (scored.get("reasons") or []):
            return "Rejected"
        if classification in {"reject", "rejected"}:
            return "Rejected"
    if scored.get("signal_id") and not allow and action == "hold":
        # Still early pipeline
        if not scored.get("scoring") and not scored.get("score"):
            return "Detected"
        return "Analyzing"
    if scored.get("score") is not None or scored.get("scoring"):
        return "Analyzing"
    return "Detected"


def build_managed_signal(
    *,
    scored: dict[str, Any],
    analysis: dict[str, Any] | None = None,
    market: dict[str, Any] | None = None,
    strategy_id: str | None = None,
    timeframe: str | None = None,
    fee_net: dict[str, Any] | None = None,
    risk: Any = None,
    price: float | None = None,
    exec_result: dict[str, Any] | None = None,
    existing: dict[str, Any] | None = None,
    cfg: SignalManagementConfig | None = None,
) -> dict[str, Any]:
    cfg = cfg or SignalManagementConfig()
    analysis = analysis or {}
    market = market or {}
    snap = scored.get("analysis_snapshot") or {}
    ind = (snap.get("indicators") or analysis.get("indicators") or {}) if isinstance(snap, dict) else {}
    if not ind and isinstance(analysis.get("indicators"), dict):
        ind = analysis["indicators"]
    reg = (snap.get("regression") or analysis.get("regression") or {}) if isinstance(snap, dict) else {}
    if not reg and isinstance(analysis.get("regression"), dict):
        reg = analysis["regression"]
    mkt = snap.get("market") if isinstance(snap, dict) else None
    if not isinstance(mkt, dict):
        mkt = {
            "structure": market.get("structure") if isinstance(market, dict) else {},
            "volume": market.get("volume") if isinstance(market, dict) else {},
            "market_structure_trend": (
                (market.get("market_structure") or {}).get("trend")
                if isinstance(market, dict)
                else None
            ),
        }

    vals = ind.get("values") or ind
    rsi = vals.get("rsi")
    reg_dir, reg_slope = _regression_bits(reg if isinstance(reg, dict) else {})

    stop_pct = getattr(risk, "stop_loss_pct", None) if risk is not None else None
    take_pct = getattr(risk, "take_profit_pct", None) if risk is not None else None
    if stop_pct is None and isinstance(risk, dict):
        stop_pct = risk.get("stop_loss_pct")
        take_pct = risk.get("take_profit_pct")

    entry = price or snap.get("price") or scored.get("price")
    try:
        entry_f = float(entry) if entry is not None else None
    except (TypeError, ValueError):
        entry_f = None

    sl = tp = None
    if entry_f is not None and stop_pct is not None:
        try:
            sl = round(entry_f * (1.0 - float(stop_pct) / 100.0), 8)
        except (TypeError, ValueError):
            sl = None
    if entry_f is not None and take_pct is not None:
        try:
            tp = round(entry_f * (1.0 + float(take_pct) / 100.0), 8)
        except (TypeError, ValueError):
            tp = None

    # Prefer planned stop/take from stop_take / protection if present
    st_plan = scored.get("stop_take_engine") or {}
    if st_plan.get("stop_loss_price") is not None:
        sl = st_plan.get("stop_loss_price")
    if st_plan.get("take_profit_price") is not None:
        tp = st_plan.get("take_profit_price")

    fee = fee_net or scored.get("fee_net_profit") or {}
    net_reward = fee.get("net_pnl_usdt")
    if net_reward is None:
        net_reward = fee.get("expected_net_pnl_usdt")

    created = (existing or {}).get("signal_created_time") or time.time()
    expiry = (existing or {}).get("signal_expiry")
    if expiry is None:
        expiry = created + float(cfg.default_expiry_sec)

    status = _derive_status(scored=scored, exec_result=exec_result, existing=existing)
    # Expire if past expiry and not executed/cancelled
    if status not in EXECUTED_OR_TERMINAL and expiry and time.time() > float(expiry):
        status = "Expired"

    direction = scored.get("action") or "hold"
    if direction == "buy":
        direction = "BUY"
    elif direction == "sell":
        direction = "EXIT"  # spot-only; never short
    else:
        direction = str(direction).upper() if direction else "HOLD"

    decision = {
        "accepted": status in {"Qualified", "Paper Executed"},
        "rejected": status == "Rejected",
        "reasons": list(scored.get("reasons") or []),
        "mandatory_failed": list((scored.get("mandatory_conditions") or {}).get("failed") or []),
        "mandatory_passed": list((scored.get("mandatory_conditions") or {}).get("passed") or []),
        "classification": scored.get("classification"),
        "classification_label": scored.get("classification_label"),
        "allow_trade": bool(scored.get("allow_trade")),
        "executable_buy_candidate": bool(scored.get("executable_buy_candidate")),
        "fee_gate": {
            "allow_entry": fee.get("allow_entry"),
            "rejected": fee.get("rejected"),
            "reasons": fee.get("reasons"),
            "net_to_cost_ratio": fee.get("net_to_cost_ratio"),
        },
        "inspect_note": "Admin can inspect why a signal was accepted or rejected via /decision.",
    }

    sid = str(
        scored.get("signal_id")
        or (existing or {}).get("signal_id")
        or (snap.get("signal_id") if isinstance(snap, dict) else "")
        or ""
    )

    record = {
        "signal_id": sid,
        "symbol": scored.get("symbol") or snap.get("symbol") or (existing or {}).get("symbol"),
        "strategy": strategy_id or scored.get("strategy_id") or (existing or {}).get("strategy") or "default",
        "direction": direction,
        "timeframe": timeframe or scored.get("timeframe") or (existing or {}).get("timeframe") or "15m",
        "signal_score": scored.get("score"),
        "regression_direction": reg_dir,
        "regression_slope": reg_slope,
        "rsi": rsi,
        "ema_status": _ema_status(ind if isinstance(ind, dict) else {}),
        "macd_status": _macd_status(ind if isinstance(ind, dict) else {}),
        "volume_status": _volume_status(mkt if isinstance(mkt, dict) else {}, ind if isinstance(ind, dict) else {}),
        "market_structure": _market_structure_label(mkt if isinstance(mkt, dict) else {}, scored),
        "expected_entry": entry_f,
        "expected_stop_loss": sl,
        "expected_take_profit": tp,
        "expected_net_reward": net_reward,
        "signal_created_time": created,
        "signal_expiry": expiry,
        "signal_status": status,
        "decision": decision,
        "updated_at": time.time(),
        "immutable": status in POST_EXECUTION_LOCKED,
        "section": "15_admin_signal_management_page",
    }
    # Preserve audit trail on record
    record["change_log"] = list((existing or {}).get("change_log") or [])
    return record


class SignalManagementEngine:
    def __init__(self, cfg: SignalManagementConfig | None = None) -> None:
        self.cfg = cfg or SignalManagementConfig()

    def catalog(self) -> dict[str, Any]:
        return {
            "ok": True,
            "section": "15_admin_signal_management_page",
            "statuses": list(SIGNAL_STATUSES),
            "display_fields": list(DISPLAY_FIELDS),
            "config": self.cfg.as_dict(),
            "hard_rule": self.cfg.as_dict()["hard_rule"],
        }

    def list_signals(
        self,
        *,
        status: str | None = None,
        symbol: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        data = load_records(limit=self.cfg.max_records)
        rows = list(data.get("signals") or [])
        # Expire stale open signals on read
        changed = False
        now = time.time()
        for i, row in enumerate(rows):
            if row.get("signal_status") not in EXECUTED_OR_TERMINAL:
                exp = row.get("signal_expiry")
                if exp is not None and now > float(exp):
                    rows[i] = {**row, "signal_status": "Expired", "immutable": False, "updated_at": now}
                    changed = True
        if changed:
            save_records(rows, max_records=self.cfg.max_records)
        if status:
            rows = [r for r in rows if r.get("signal_status") == status]
        if symbol:
            sym = symbol.upper().replace("-", "/")
            rows = [r for r in rows if str(r.get("symbol") or "").upper().replace("-", "/") == sym]
        rows = list(reversed(rows))[: max(1, min(int(limit), 500))]
        return {
            "ok": True,
            "count": len(rows),
            "signals": rows,
            "display_fields": list(DISPLAY_FIELDS),
            "statuses": list(SIGNAL_STATUSES),
        }

    def get_signal(self, signal_id: str) -> dict[str, Any] | None:
        for row in load_records(limit=self.cfg.max_records).get("signals") or []:
            if row.get("signal_id") == signal_id:
                return row
        return None

    def inspect_decision(self, signal_id: str) -> dict[str, Any]:
        row = self.get_signal(signal_id)
        if not row:
            return {"ok": False, "reason": "signal_not_found", "signal_id": signal_id}
        decision = row.get("decision") or {}
        return {
            "ok": True,
            "signal_id": signal_id,
            "signal_status": row.get("signal_status"),
            "accepted": decision.get("accepted"),
            "rejected": decision.get("rejected"),
            "why": {
                "reasons": decision.get("reasons") or [],
                "mandatory_failed": decision.get("mandatory_failed") or [],
                "mandatory_passed": decision.get("mandatory_passed") or [],
                "classification": decision.get("classification"),
                "classification_label": decision.get("classification_label"),
                "allow_trade": decision.get("allow_trade"),
                "executable_buy_candidate": decision.get("executable_buy_candidate"),
                "fee_gate": decision.get("fee_gate"),
            },
            "summary": self._decision_summary(row),
            "immutable": bool(row.get("immutable")),
            "change_log": list(row.get("change_log") or []),
        }

    @staticmethod
    def _decision_summary(row: dict[str, Any]) -> str:
        status = row.get("signal_status")
        decision = row.get("decision") or {}
        if status == "Paper Executed":
            return "Signal was qualified and paper-executed."
        if status == "Qualified":
            return "Signal passed scoring and mandatory gates (accepted for paper path)."
        if status == "Rejected":
            failed = decision.get("mandatory_failed") or []
            reasons = decision.get("reasons") or []
            bits = failed or [r for r in reasons if "reject" in str(r).lower() or "mandatory" in str(r).lower()]
            if bits:
                return "Rejected because: " + ", ".join(str(b) for b in bits[:8])
            return "Rejected by scoring/mandatory/fee gates."
        if status == "Expired":
            return "Signal expired before execution."
        if status == "Cancelled":
            return "Signal cancelled (see change_log)."
        if status == "Analyzing":
            return "Signal is under analysis; not yet qualified."
        return "Signal detected; awaiting analysis."

    def upsert(self, record: dict[str, Any]) -> dict[str, Any]:
        data = load_records(limit=self.cfg.max_records)
        rows = list(data.get("signals") or [])
        sid = record.get("signal_id")
        if not sid:
            return {"ok": False, "reason": "missing_signal_id"}
        existing = next((r for r in rows if r.get("signal_id") == sid), None)
        # Never overwrite core fields after Paper Executed
        if existing and existing.get("signal_status") in POST_EXECUTION_LOCKED:
            # Allow refresh of status label only if already locked; keep core
            merged = {**existing, "updated_at": time.time()}
            save_records(
                [r if r.get("signal_id") != sid else merged for r in rows],
                max_records=self.cfg.max_records,
            )
            return {"ok": True, "signal": merged, "locked": True, "note": "historical_signal_immutable_after_execution"}
        if existing:
            record["signal_created_time"] = existing.get("signal_created_time") or record.get("signal_created_time")
            record["change_log"] = list(existing.get("change_log") or [])
            if existing.get("signal_status") in {"Cancelled", "Expired"} and record.get("signal_status") not in POST_EXECUTION_LOCKED:
                # Keep terminal cancel/expiry unless paper executed
                if existing.get("signal_status") == "Cancelled":
                    record["signal_status"] = "Cancelled"
        rows = [r for r in rows if r.get("signal_id") != sid]
        rows.append(record)
        save_records(rows, max_records=self.cfg.max_records)
        return {"ok": True, "signal": record, "locked": False}

    def upsert_from_cycle(
        self,
        *,
        scored: dict[str, Any],
        analysis: dict[str, Any] | None = None,
        market: dict[str, Any] | None = None,
        strategy_id: str | None = None,
        timeframe: str | None = None,
        fee_net: dict[str, Any] | None = None,
        risk: Any = None,
        price: float | None = None,
        exec_result: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        sid = scored.get("signal_id")
        if not sid:
            return {"ok": False, "reason": "no_signal_id"}
        existing = self.get_signal(str(sid))
        record = build_managed_signal(
            scored=scored,
            analysis=analysis,
            market=market,
            strategy_id=strategy_id,
            timeframe=timeframe,
            fee_net=fee_net,
            risk=risk,
            price=price,
            exec_result=exec_result,
            existing=existing,
            cfg=self.cfg,
        )
        return self.upsert(record)

    def admin_change(
        self,
        *,
        signal_id: str,
        actor: str,
        action: str,
        note: str,
        fields: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Admin mutation — always audited. Never silently alter post-execution history."""
        row = self.get_signal(signal_id)
        if not row:
            return {"ok": False, "reason": "signal_not_found"}
        fields = fields or {}
        action = (action or "").strip().lower()
        note = (note or "").strip()
        if not note:
            return {"ok": False, "reason": "note_required_for_audit"}

        locked = row.get("signal_status") in POST_EXECUTION_LOCKED or bool(row.get("immutable"))

        if locked and action in {"edit", "set_fields", "mutate"}:
            audit = append_audit(
                {
                    "signal_id": signal_id,
                    "actor": actor or "admin",
                    "action": action,
                    "allowed": False,
                    "reason": "historical_signal_immutable_after_execution",
                    "attempted_fields": list(fields.keys()),
                    "note": note,
                }
            )
            return {
                "ok": False,
                "reason": "historical_signal_immutable_after_execution",
                "hard_rule": "never_silently_change_historical_signal_after_execution",
                "audit": audit,
                "signal": row,
            }

        before = {k: row.get(k) for k in list(fields.keys()) + ["signal_status"]}
        updated = dict(row)

        if action == "cancel":
            if locked:
                audit = append_audit(
                    {
                        "signal_id": signal_id,
                        "actor": actor or "admin",
                        "action": "cancel",
                        "allowed": False,
                        "reason": "cannot_cancel_after_paper_execution",
                        "note": note,
                    }
                )
                return {
                    "ok": False,
                    "reason": "cannot_cancel_after_paper_execution",
                    "audit": audit,
                    "signal": row,
                }
            updated["signal_status"] = "Cancelled"
        elif action == "expire":
            if locked:
                audit = append_audit(
                    {
                        "signal_id": signal_id,
                        "actor": actor or "admin",
                        "action": "expire",
                        "allowed": False,
                        "reason": "cannot_expire_after_paper_execution",
                        "note": note,
                    }
                )
                return {"ok": False, "reason": "cannot_expire_after_paper_execution", "audit": audit, "signal": row}
            updated["signal_status"] = "Expired"
            updated["signal_expiry"] = time.time()
        elif action in {"annotate", "note"}:
            # Notes only — no core field changes
            pass
        elif action in {"edit", "set_fields"}:
            for key, val in fields.items():
                if key in CORE_IMMUTABLE_FIELDS or key == "signal_id":
                    continue  # never rewrite identity/decision core via loose edit pre-exec either for decision
                if key in DISPLAY_FIELDS and key not in {
                    "signal_status",
                    "signal_expiry",
                }:
                    # Pre-execution: still log but allow only expiry/status style ops via dedicated actions
                    continue
                if key == "signal_expiry":
                    updated["signal_expiry"] = val
                elif key == "signal_status" and val in SIGNAL_STATUSES and val not in POST_EXECUTION_LOCKED:
                    updated["signal_status"] = val
        else:
            return {"ok": False, "reason": f"unknown_action:{action}"}

        after = {k: updated.get(k) for k in before.keys()}
        log_entry = {
            "ts": time.time(),
            "actor": actor or "admin",
            "action": action,
            "note": note,
            "before": before,
            "after": after,
        }
        updated["change_log"] = list(row.get("change_log") or []) + [log_entry]
        updated["updated_at"] = time.time()
        updated["immutable"] = updated.get("signal_status") in POST_EXECUTION_LOCKED

        data = load_records(limit=self.cfg.max_records)
        rows = [updated if r.get("signal_id") == signal_id else r for r in (data.get("signals") or [])]
        save_records(rows, max_records=self.cfg.max_records)
        audit = append_audit(
            {
                "signal_id": signal_id,
                "actor": actor or "admin",
                "action": action,
                "allowed": True,
                "note": note,
                "before": before,
                "after": after,
            }
        )
        return {"ok": True, "signal": updated, "audit": audit}

    def audit_log(self, *, signal_id: str | None = None, limit: int = 100) -> dict[str, Any]:
        data = load_audit(limit=max(limit, 200))
        entries = list(data.get("entries") or [])
        if signal_id:
            entries = [e for e in entries if e.get("signal_id") == signal_id]
        entries = list(reversed(entries))[: max(1, min(int(limit), 500))]
        return {"ok": True, "count": len(entries), "entries": entries}
