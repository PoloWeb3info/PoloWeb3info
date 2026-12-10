"""Gate Intelligence — unified PASS/FAIL board + attribution store.

Upgrade 6: Analysis shows structured gate results (not only string reasons).
Every gate evaluation records:
  - when PASS/FAIL happened
  - which data drove the decision
  - which rule version was used
  - which gate cancelled the trade (blocking_gate)
  - whether the same setup later succeeded or failed

Does NOT auto-change gates/thresholds — diagnostics only.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any

GATE_INTELLIGENCE_ENGINE = "gate_intelligence_v1"
GATE_RULE_VERSION = "gate_rules_v6.1"

# Display board order (matches user example + key upgrades)
DISPLAY_GATE_ORDER = (
    "candle_confirmation",
    "pullback_zone",
    "liquidity_sweep",
    "risk_reward",
    "extended_price",
    "htf_trend",
    "late_entry",
    "final_decision",
)

DISPLAY_GATE_LABELS = {
    "candle_confirmation": "Candle Confirmation",
    "pullback_zone": "Pullback Zone",
    "liquidity_sweep": "Liquidity Sweep",
    "risk_reward": "Risk/Reward",
    "extended_price": "Extended Price Filter",
    "htf_trend": "HTF Trend",
    "late_entry": "Late Entry Protection",
    "final_decision": "Final Decision",
}


def _f(v: Any, default: float | None = None) -> float | None:
    try:
        if v is None:
            return default
        return float(v)
    except (TypeError, ValueError):
        return default


def _status(pass_: bool | None, *, wait: bool = False) -> str:
    if wait:
        return "WAIT"
    if pass_ is True:
        return "PASS"
    if pass_ is False:
        return "FAIL"
    return "N/A"


def _gate(
    *,
    gate_id: str,
    status: str,
    pass_: bool | None,
    source: str,
    rule_version: str,
    data: dict[str, Any] | None = None,
    message: str | None = None,
    blocking: bool = False,
    ts: float | None = None,
) -> dict[str, Any]:
    return {
        "id": gate_id,
        "label": DISPLAY_GATE_LABELS.get(gate_id, gate_id),
        "status": status,
        "pass": pass_,
        "source": source,
        "rule_version": rule_version,
        "data": data or {},
        "message": message,
        "blocking": bool(blocking),
        "evaluated_at": float(ts if ts is not None else time.time()),
    }


def _intended_side(td: dict[str, Any]) -> str:
    side = str(td.get("decision") or "").upper()
    if side in {"LONG", "SHORT"}:
        return side
    for key in ("adaptive_entry", "advanced_entry", "candle_entry", "output"):
        blob = td.get(key) or {}
        if isinstance(blob, dict):
            s = str(blob.get("decision") or blob.get("side") or "").upper()
            if s in {"LONG", "SHORT"}:
                return s
    mt = str(td.get("market_trend") or "").lower()
    if "bear" in mt or "down" in mt:
        return "SHORT"
    if "bull" in mt or "up" in mt:
        return "LONG"
    return side or "WAIT"


def _candle_gates(td: dict[str, Any], *, ts: float) -> list[dict[str, Any]]:
    candle = td.get("candle_entry") or td.get("candle_entry_quality") or {}
    gates = (candle.get("gates") if isinstance(candle, dict) else None) or {}
    rv = str(candle.get("rule") or "trend_ne_entry_pullback_pressure_candle")
    side = _intended_side(td)
    out: list[dict[str, Any]] = []

    pb = gates.get("pullback_zone")
    if pb is True:
        pb_status, pb_pass = "PASS", True
    elif pb is False:
        pb_status, pb_pass = "FAIL", False
    elif side not in {"LONG", "SHORT"}:
        pb_status, pb_pass = "WAIT", None
    else:
        pb_status, pb_pass = "N/A", None
    out.append(
        _gate(
            gate_id="pullback_zone",
            status=pb_status,
            pass_=pb_pass,
            source="candle_entry",
            rule_version=rv,
            data={
                "pullback_zone": pb,
                "pressure_fade": gates.get("pressure_fade"),
                "zone": candle.get("zone"),
                "need": candle.get("need"),
                "reason": candle.get("reason"),
            },
            message=str(candle.get("reason") or "") or None,
            ts=ts,
        )
    )

    cc = gates.get("candle_confirm")
    if cc is True:
        cc_status, cc_pass = "PASS", True
    elif cc is False:
        # Explicit fail — use WAIT label when final decision is already WAIT (UI example)
        final = str(td.get("decision") or "").upper()
        cc_status = "WAIT" if final == "WAIT" else "FAIL"
        cc_pass = False
    elif side not in {"LONG", "SHORT"}:
        cc_status, cc_pass = "WAIT", None
    else:
        if candle.get("ok") is True:
            cc_status, cc_pass = "PASS", True
        elif candle.get("ok") is False:
            final = str(td.get("decision") or "").upper()
            cc_status = "WAIT" if final == "WAIT" else "FAIL"
            cc_pass = False
        else:
            cc_status, cc_pass = "N/A", None
    out.append(
        _gate(
            gate_id="candle_confirmation",
            status=cc_status,
            pass_=cc_pass,
            source="candle_entry",
            rule_version=rv,
            data={
                "candle_confirm": cc,
                "confirm": candle.get("confirm"),
                "pattern": candle.get("pattern"),
                "labels": candle.get("labels"),
                "reason": candle.get("reason"),
            },
            message=str(candle.get("reason") or candle.get("confirm") or "") or None,
            ts=ts,
        )
    )
    return out


def _sweep_gate(td: dict[str, Any], *, ts: float) -> dict[str, Any]:
    adaptive = td.get("adaptive_entry") or {}
    advanced = td.get("advanced_entry") or {}
    family = str(adaptive.get("family") or "")
    fam_gates = adaptive.get("family_gates") or adaptive.get("gates") or {}
    adv_gates = advanced.get("gates") or {}
    sweep_req = bool(
        (adaptive.get("sweep_required") if "sweep_required" in adaptive else None)
        or family == "liquidity_reversal"
        or (adaptive.get("profile") or {}).get("sweep_required")
    )
    # Prefer adaptive family sweep / liquidity_sweep from advanced
    sweep_ok = None
    if "sweep" in fam_gates:
        sweep_ok = bool(fam_gates.get("sweep"))
    elif "liquidity_sweep" in adv_gates:
        sweep_ok = bool(adv_gates.get("liquidity_sweep"))
    elif "liquidity_sweep" in (adaptive.get("gates") or {}):
        sweep_ok = bool((adaptive.get("gates") or {}).get("liquidity_sweep"))

    shared = adaptive.get("shared_components") or {}
    sweep_detail = (
        shared.get("liquidity_sweep")
        or (advanced.get("steps") or {}).get("2_liquidity_sweep")
        or {}
    )

    if not sweep_req:
        # Optional for Trend Pullback / Range — show PASS even if soft-eval failed
        status, pass_ = "PASS", True
        message = (
            "Sweep not mandatory for this family"
            if sweep_ok is not True
            else None
        )
    elif sweep_ok is True:
        status, pass_ = "PASS", True
        message = None
    elif sweep_ok is False:
        status, pass_ = "FAIL", False
        message = str(
            adaptive.get("failed_step")
            or advanced.get("failed_step")
            or "liquidity_sweep_failed"
        )
    else:
        status, pass_ = "N/A", None
        message = "Sweep not evaluated"

    rv = str(
        adaptive.get("engine")
        or advanced.get("engine")
        or "adaptive_entry_engine_v1"
    )
    return _gate(
        gate_id="liquidity_sweep",
        status=status,
        pass_=pass_,
        source="adaptive_entry" if family else "advanced_entry",
        rule_version=rv,
        data={
            "family": family,
            "sweep_required": sweep_req,
            "sweep_ok": sweep_ok,
            "soft": (sweep_detail.get("soft") if isinstance(sweep_detail, dict) else None),
            "detail": {
                k: sweep_detail.get(k)
                for k in ("ok", "soft", "reason", "sweep")
                if isinstance(sweep_detail, dict) and k in sweep_detail
            },
        },
        message=message,
        ts=ts,
    )


def _rr_gate(td: dict[str, Any], *, ts: float) -> dict[str, Any]:
    blocks = td.get("trade_blocks") or {}
    drr = td.get("dynamic_rr") or {}
    rr = _f(td.get("risk_reward"))
    net = _f(drr.get("net_rr"))
    gross = _f(drr.get("gross_rr") or rr)
    block_ids = {b.get("id") for b in (blocks.get("blocks") or []) if isinstance(b, dict)}
    rr_fail = bool(
        {"net_rr_below_min", "rr_below_1_to_2"} & block_ids
        or (drr.get("ok") is False)
    )
    if rr_fail:
        status, pass_ = "FAIL", False
    elif gross is not None and (net is None or net >= 1.5) and (gross >= 2.0 or blocks.get("ok")):
        status, pass_ = "PASS", True
    elif side_has_decision(td) and gross is not None:
        status, pass_ = ("PASS" if not rr_fail else "FAIL"), (not rr_fail)
    else:
        status, pass_ = "N/A", None
    primary = drr.get("primary") or (
        "net_rr_below_min"
        if "net_rr_below_min" in block_ids
        else ("rr_below_1_to_2" if "rr_below_1_to_2" in block_ids else None)
    )
    return _gate(
        gate_id="risk_reward",
        status=status,
        pass_=pass_,
        source="dynamic_rr" if drr else "trade_blocks",
        rule_version=str(drr.get("engine") or "dynamic_rr_engine_v1"),
        data={
            "gross_rr": gross,
            "net_rr": net,
            "min_gross": 2.0,
            "min_net": 1.5,
            "problems": drr.get("problems") or [],
            "primary": primary,
        },
        message=(
            f"Gross {gross} / Net {net}" if gross is not None else primary
        ),
        ts=ts,
    )


def side_has_decision(td: dict[str, Any]) -> bool:
    d = str(td.get("decision") or "").upper()
    # When final is WAIT, still evaluate vs intended side from output/candle
    if d in {"LONG", "SHORT"}:
        return True
    out = td.get("output") or {}
    od = str(out.get("decision") or "").upper()
    if od in {"LONG", "SHORT"}:
        return True
    # Use market side from candle/adaptive
    for key in ("candle_entry", "adaptive_entry", "advanced_entry"):
        blob = td.get(key) or {}
        side = str(blob.get("decision") or blob.get("side") or "").upper()
        if side in {"LONG", "SHORT"}:
            return True
    return False


def _extended_gate(td: dict[str, Any], *, ts: float) -> dict[str, Any]:
    blocks = td.get("trade_blocks") or {}
    block_list = [b for b in (blocks.get("blocks") or []) if isinstance(b, dict)]
    ext = next(
        (
            b
            for b in block_list
            if str(b.get("id") or "") in {"price_extended_high", "price_extended_low"}
        ),
        None,
    )
    late = td.get("late_entry") or {}
    late_ext = (late.get("extension") or {}) if isinstance(late, dict) else {}
    if ext:
        detail = ext.get("detail") or {}
        action = str(ext.get("action") or "")
        msg = (
            "Shorting at an extended low is forbidden."
            if ext.get("id") == "price_extended_low"
            else (
                "Going long at an extended high is forbidden."
                if ext.get("id") == "price_extended_high"
                else str(ext.get("id"))
            )
        )
        return _gate(
            gate_id="extended_price",
            status="FAIL",
            pass_=False,
            source="trade_blocks",
            rule_version=str(blocks.get("rule") or "entry_filters_never_reverse_side"),
            data={
                "block_id": ext.get("id"),
                "action": action,
                "detail": detail,
                "atr_extension": late_ext.get("atr") or detail.get("atr_mult"),
            },
            message=msg,
            blocking=True,
            ts=ts,
        )
    if late_ext.get("hard_extended"):
        return _gate(
            gate_id="extended_price",
            status="FAIL",
            pass_=False,
            source="late_entry",
            rule_version=str(late.get("engine") or "late_entry_protection_v1"),
            data={"extension": late_ext, "primary": late.get("primary")},
            message=str(late.get("primary") or "price_already_far_atr"),
            ts=ts,
        )
    if side_has_decision(td) or block_list or late:
        return _gate(
            gate_id="extended_price",
            status="PASS",
            pass_=True,
            source="trade_blocks",
            rule_version=str(blocks.get("rule") or "entry_filters_never_reverse_side"),
            data={"extension": late_ext or None},
            message=None,
            ts=ts,
        )
    return _gate(
        gate_id="extended_price",
        status="N/A",
        pass_=None,
        source="trade_blocks",
        rule_version="entry_filters_never_reverse_side",
        data={},
        ts=ts,
    )


def _htf_gate(td: dict[str, Any], *, ts: float) -> dict[str, Any]:
    blocks = td.get("trade_blocks") or {}
    block_list = [b for b in (blocks.get("blocks") or []) if isinstance(b, dict)]
    htf = next(
        (
            b
            for b in block_list
            if str(b.get("id") or "").startswith("htf_")
        ),
        None,
    )
    if htf:
        return _gate(
            gate_id="htf_trend",
            status="FAIL",
            pass_=False,
            source="trade_blocks",
            rule_version=str(blocks.get("rule") or "entry_filters_never_reverse_side"),
            data={"block_id": htf.get("id"), "detail": htf.get("detail")},
            message=str(htf.get("id")),
            ts=ts,
        )
    return _gate(
        gate_id="htf_trend",
        status="PASS" if side_has_decision(td) or blocks else "N/A",
        pass_=True if side_has_decision(td) or blocks else None,
        source="trade_blocks",
        rule_version=str(blocks.get("rule") or "entry_filters_never_reverse_side"),
        data={},
        ts=ts,
    )


def _late_gate(td: dict[str, Any], *, ts: float) -> dict[str, Any]:
    late = td.get("late_entry") or {}
    if not late:
        return _gate(
            gate_id="late_entry",
            status="N/A",
            pass_=None,
            source="late_entry",
            rule_version="late_entry_protection_v1",
            data={},
            ts=ts,
        )
    if late.get("late"):
        return _gate(
            gate_id="late_entry",
            status="FAIL",
            pass_=False,
            source="late_entry",
            rule_version=str(late.get("engine") or "late_entry_protection_v1"),
            data={
                "primary": late.get("primary"),
                "status": late.get("status"),
                "blocks": [
                    b.get("id")
                    for b in (late.get("blocks") or [])
                    if isinstance(b, dict)
                ],
            },
            message=str(late.get("primary") or late.get("status") or "late_entry_blocked"),
            blocking=True,
            ts=ts,
        )
    return _gate(
        gate_id="late_entry",
        status="PASS",
        pass_=True,
        source="late_entry",
        rule_version=str(late.get("engine") or "late_entry_protection_v1"),
        data={"eligible": late.get("eligible"), "status": late.get("status")},
        ts=ts,
    )


def _final_message(td: dict[str, Any], blocking: dict[str, Any] | None) -> str:
    decision = str(td.get("decision") or "WAIT").upper()
    should = bool(td.get("should_trade"))
    if should and decision in {"LONG", "SHORT"}:
        return f"{decision} — all required gates passed."
    if blocking:
        msg = blocking.get("message") or blocking.get("id") or "gate_failed"
        # Prefer human extended-price copy
        if blocking.get("id") == "extended_price" and blocking.get("message"):
            return f"WAIT — {blocking['message']}"
        label = blocking.get("label") or blocking.get("id")
        return f"WAIT — blocked by {label}: {msg}"
    reasons = td.get("reasons") or []
    if reasons:
        return f"WAIT — {reasons[0]}"
    return "WAIT — no tradeable setup."


def _pick_blocking(gates: list[dict[str, Any]], td: dict[str, Any]) -> dict[str, Any] | None:
    """Priority matches live place authority."""
    ede = td.get("entry_decision_engine") or {}
    if ede and ede.get("ok") is False:
        return {
            "id": "entry_decision_engine",
            "label": "Entry Decision Engine",
            "source": "entry_decision_engine",
            "message": str(ede.get("primary") or "ede_blocked"),
            "rule_version": str(ede.get("engine") or "entry_decision_engine_v1"),
            "data": {"primary": ede.get("primary"), "blocks": ede.get("blocks")},
        }
    # Explicit FAIL gates in display priority
    priority = (
        "extended_price",
        "late_entry",
        "htf_trend",
        "risk_reward",
        "pullback_zone",
        "candle_confirmation",
        "liquidity_sweep",
    )
    by_id = {g["id"]: g for g in gates}
    for gid in priority:
        g = by_id.get(gid)
        if g and g.get("pass") is False:
            return g
    adaptive = td.get("adaptive_entry") or {}
    if adaptive.get("failed_step") and adaptive.get("failed_step") != "adaptive_wait_plan":
        return {
            "id": str(adaptive.get("failed_step")),
            "label": "Adaptive Entry",
            "source": "adaptive_entry",
            "message": str(adaptive.get("failed_step")),
            "rule_version": str(adaptive.get("engine") or "adaptive_entry_engine_v1"),
            "data": {"failed_gates": adaptive.get("failed_gates")},
        }
    blocks = td.get("trade_blocks") or {}
    if blocks.get("primary"):
        return {
            "id": str(blocks.get("primary")),
            "label": str(blocks.get("primary")),
            "source": "trade_blocks",
            "message": str(blocks.get("primary")),
            "rule_version": str(blocks.get("rule") or "entry_filters_never_reverse_side"),
            "data": {},
        }
    return None


def build_gate_intelligence(
    trade_decision: dict[str, Any] | None = None,
    *,
    report: dict[str, Any] | None = None,
    ede: dict[str, Any] | None = None,
    ts: float | None = None,
) -> dict[str, Any]:
    """Build the Analysis Gate Intelligence board from a trade_decision payload."""
    td = dict(trade_decision or {})
    if ede is not None:
        td["entry_decision_engine"] = ede
    elif report and isinstance(report.get("entry_decision_engine"), dict):
        td.setdefault("entry_decision_engine", report["entry_decision_engine"])
    # Merge mirrors from report when td is thin
    if report:
        for key in (
            "candle_entry",
            "trade_blocks",
            "advanced_entry",
            "adaptive_entry",
            "late_entry",
            "dynamic_rr",
            "market_regime",
            "entry_decision_engine",
        ):
            if key not in td and report.get(key) is not None:
                td[key] = report[key]
            # Prefer nested on td
            if key == "candle_entry" and not td.get("candle_entry"):
                nested = (report.get("trade_decision") or {}).get("candle_entry")
                if nested:
                    td["candle_entry"] = nested

    now = float(ts if ts is not None else time.time())
    symbol = str(td.get("symbol") or (report or {}).get("symbol") or "")
    decision = str(td.get("decision") or (report or {}).get("decision") or "WAIT").upper()
    setup_score = _f(td.get("setup_score") or (report or {}).get("setup_score"))
    intended = decision
    if decision == "WAIT":
        # Prefer last directional intent from adaptive/candle
        for blob in (
            td.get("adaptive_entry"),
            td.get("advanced_entry"),
            td.get("candle_entry"),
            report,
        ):
            if isinstance(blob, dict):
                side = str(blob.get("decision") or blob.get("side") or "").upper()
                if side in {"LONG", "SHORT"}:
                    intended = side
                    break
        if intended == "WAIT":
            mt = str(td.get("market_trend") or "").lower()
            if "bear" in mt or "down" in mt:
                intended = "SHORT"
            elif "bull" in mt or "up" in mt:
                intended = "LONG"

    candle_parts = _candle_gates(td, ts=now)
    # Reorder: candle_confirmation first in board, then pullback
    by_id = {g["id"]: g for g in candle_parts}
    gates: list[dict[str, Any]] = []
    if "candle_confirmation" in by_id:
        gates.append(by_id["candle_confirmation"])
    if "pullback_zone" in by_id:
        gates.append(by_id["pullback_zone"])
    gates.append(_sweep_gate(td, ts=now))
    gates.append(_rr_gate(td, ts=now))
    gates.append(_extended_gate(td, ts=now))
    gates.append(_htf_gate(td, ts=now))
    gates.append(_late_gate(td, ts=now))

    blocking = _pick_blocking(gates, td)
    for g in gates:
        g["blocking"] = bool(
            blocking
            and (
                g.get("id") == blocking.get("id")
                or (
                    blocking.get("id") in {"price_extended_low", "price_extended_high"}
                    and g.get("id") == "extended_price"
                )
            )
        )

    final_msg = _final_message(td, blocking)
    final_pass = bool(td.get("should_trade")) and decision in {"LONG", "SHORT"}
    final = _gate(
        gate_id="final_decision",
        status="PASS" if final_pass else "WAIT",
        pass_=True if final_pass else False,
        source="gate_intelligence",
        rule_version=GATE_RULE_VERSION,
        data={
            "decision": decision,
            "should_trade": bool(td.get("should_trade")),
            "intended_side": intended,
            "blocking_gate": (blocking or {}).get("id"),
        },
        message=final_msg,
        blocking=not final_pass,
        ts=now,
    )
    gates.append(final)

    # Stable order
    ordered = []
    seen = set()
    for gid in DISPLAY_GATE_ORDER:
        g = next((x for x in gates if x["id"] == gid), None)
        if g:
            ordered.append(g)
            seen.add(gid)
    for g in gates:
        if g["id"] not in seen:
            ordered.append(g)

    adaptive = td.get("adaptive_entry") or {}
    regime = td.get("market_regime") or adaptive.get("market_regime") or {}

    return {
        "ok": True,
        "engine": GATE_INTELLIGENCE_ENGINE,
        "rule_version": GATE_RULE_VERSION,
        "evaluated_at": now,
        "symbol": symbol,
        "side": intended if intended in {"LONG", "SHORT"} else decision,
        "decision": decision,
        "setup_score": round(setup_score, 3) if setup_score is not None else None,
        "should_trade": bool(td.get("should_trade")),
        "family": adaptive.get("family") or td.get("strategy_family"),
        "regime": (regime.get("regime") if isinstance(regime, dict) else None)
        or td.get("regime"),
        "blocking_gate": (blocking or {}).get("id"),
        "blocking_source": (blocking or {}).get("source"),
        "blocking_message": (blocking or {}).get("message"),
        "final_message": final_msg,
        "gates": ordered,
        "board": [
            {
                "id": g["id"],
                "label": g["label"],
                "status": g["status"],
                "message": g.get("message"),
                "blocking": g.get("blocking"),
            }
            for g in ordered
        ],
        "note": (
            "Gate Intelligence diagnostics — PASS/FAIL with data + rule version. "
            "Does not auto-change gates or thresholds."
        ),
        "auto_mutation_allowed": False,
        "fills_invented": False,
        "profitability_promised": False,
    }


def setup_fingerprint(
    *,
    symbol: str,
    side: str,
    family: str | None = None,
    blocking_gate: str | None = None,
    rule_version: str = GATE_RULE_VERSION,
) -> str:
    return "|".join(
        [
            str(symbol or "").upper(),
            str(side or "").upper(),
            str(family or "-"),
            str(blocking_gate or "-"),
            str(rule_version or GATE_RULE_VERSION),
        ]
    )


class GateIntelligenceStore:
    """Append-only gate evaluation log + outcome linkage."""

    name = GATE_INTELLIGENCE_ENGINE

    def __init__(self, data_dir: Path | None = None, *, max_events: int = 2000):
        self.data_dir = Path(data_dir) if data_dir else Path(".")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.data_dir / "gate_intelligence.json"
        self.max_events = int(max_events)
        self._lock = threading.RLock()
        self.events: list[dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        with self._lock:
            if not self.path.exists():
                return
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and isinstance(raw.get("events"), list):
                    self.events = list(raw["events"])
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                self.events = []

    def _persist(self) -> None:
        payload = {
            "engine": self.name,
            "rule_version": GATE_RULE_VERSION,
            "updated_at": time.time(),
            "events": deepcopy(self.events[-self.max_events :]),
            "auto_mutation_allowed": False,
            "note": "Gate PASS/FAIL log — diagnostics only; never auto-mutates thresholds",
        }
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.path)

    def record_evaluation(
        self,
        board: dict[str, Any],
        *,
        position_id: str | None = None,
        placed: bool = False,
        dedupe_sec: float = 900.0,
    ) -> dict[str, Any]:
        with self._lock:
            event_id = uuid.uuid4().hex[:12]
            fp = setup_fingerprint(
                symbol=str(board.get("symbol") or ""),
                side=str(board.get("side") or board.get("decision") or ""),
                family=str(board.get("family") or ""),
                blocking_gate=str(board.get("blocking_gate") or ""),
                rule_version=str(board.get("rule_version") or GATE_RULE_VERSION),
            )
            now = float(board.get("evaluated_at") or time.time())
            # Dedupe identical setup fingerprint within window (unless placing)
            if not placed and not position_id and dedupe_sec > 0:
                for ev in reversed(self.events):
                    if str(ev.get("setup_fingerprint") or "") != fp:
                        continue
                    if now - float(ev.get("ts") or 0) <= dedupe_sec:
                        # Refresh gate snapshot on the existing row
                        ev["gates"] = board.get("gates") or ev.get("gates")
                        ev["board"] = board.get("board") or ev.get("board")
                        ev["setup_score"] = board.get("setup_score")
                        ev["final_message"] = board.get("final_message")
                        ev["decision"] = board.get("decision")
                        ev["should_trade"] = board.get("should_trade")
                        ev["last_seen_at"] = now
                        self._persist()
                        return deepcopy(ev)
                    break
            row = {
                "id": event_id,
                "ts": now,
                "symbol": board.get("symbol"),
                "side": board.get("side"),
                "decision": board.get("decision"),
                "setup_score": board.get("setup_score"),
                "should_trade": board.get("should_trade"),
                "family": board.get("family"),
                "regime": board.get("regime"),
                "blocking_gate": board.get("blocking_gate"),
                "blocking_source": board.get("blocking_source"),
                "blocking_message": board.get("blocking_message"),
                "final_message": board.get("final_message"),
                "rule_version": board.get("rule_version") or GATE_RULE_VERSION,
                "engine": board.get("engine") or GATE_INTELLIGENCE_ENGINE,
                "gates": board.get("gates") or [],
                "board": board.get("board") or [],
                "setup_fingerprint": fp,
                "position_id": position_id,
                "placed": bool(placed),
                "outcome": None,  # filled later: success/fail of same setup
                "outcome_linked": False,
            }
            self.events.append(row)
            if len(self.events) > self.max_events:
                self.events = self.events[-self.max_events :]
            self._persist()
            return deepcopy(row)

    def link_outcome(
        self,
        *,
        position_id: str | None = None,
        setup_fingerprint: str | None = None,
        trade_outcome: str | None = None,
        realized_pnl: float | None = None,
        close_reason: str | None = None,
        gate_intelligence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Attach later success/fail to the matching gate evaluation."""
        with self._lock:
            outcome = {
                "trade_outcome": trade_outcome,
                "realized_pnl": realized_pnl,
                "close_reason": close_reason,
                "linked_at": time.time(),
                "success": trade_outcome == "win"
                or (realized_pnl is not None and float(realized_pnl) > 1e-9),
                "failed": trade_outcome == "loss"
                or (realized_pnl is not None and float(realized_pnl) < -1e-9),
            }
            matched = None
            # Prefer position_id
            if position_id:
                for ev in reversed(self.events):
                    if str(ev.get("position_id") or "") == str(position_id):
                        matched = ev
                        break
            if matched is None and setup_fingerprint:
                for ev in reversed(self.events):
                    if str(ev.get("setup_fingerprint") or "") == str(setup_fingerprint):
                        matched = ev
                        break
            if matched is None and gate_intelligence:
                fp = setup_fingerprint or setup_fingerprint_from_board(gate_intelligence)
                for ev in reversed(self.events):
                    if str(ev.get("setup_fingerprint") or "") == fp:
                        matched = ev
                        break
            if matched is None:
                # Still record a synthetic outcome-only row for analytics
                board = gate_intelligence or {}
                row = {
                    "id": uuid.uuid4().hex[:12],
                    "ts": time.time(),
                    "symbol": (board or {}).get("symbol"),
                    "side": (board or {}).get("side"),
                    "decision": (board or {}).get("decision"),
                    "blocking_gate": (board or {}).get("blocking_gate"),
                    "rule_version": (board or {}).get("rule_version") or GATE_RULE_VERSION,
                    "gates": (board or {}).get("gates") or [],
                    "setup_fingerprint": setup_fingerprint
                    or setup_fingerprint_from_board(board or {}),
                    "position_id": position_id,
                    "placed": True,
                    "outcome": outcome,
                    "outcome_linked": True,
                    "synthetic_outcome_row": True,
                }
                self.events.append(row)
                self._persist()
                return deepcopy(row)

            matched["outcome"] = outcome
            matched["outcome_linked"] = True
            if position_id:
                matched["position_id"] = position_id
            self._persist()
            return deepcopy(matched)

    def effectiveness(self) -> dict[str, Any]:
        """Which gates reduce losses vs which block good setups (heuristic)."""
        with self._lock:
            stats: dict[str, dict[str, Any]] = {}
            for ev in self.events:
                bg = str(ev.get("blocking_gate") or "")
                if not bg:
                    # Count PASS-all placed outcomes under final_decision
                    if ev.get("placed") and ev.get("outcome_linked"):
                        bg = "final_decision"
                    else:
                        continue
                bucket = stats.setdefault(
                    bg,
                    {
                        "gate_id": bg,
                        "blocked_count": 0,
                        "placed_count": 0,
                        "linked_wins": 0,
                        "linked_losses": 0,
                        "blocked_then_unknown": 0,
                    },
                )
                if ev.get("placed"):
                    bucket["placed_count"] += 1
                    oc = ev.get("outcome") or {}
                    if oc.get("success"):
                        bucket["linked_wins"] += 1
                    elif oc.get("failed"):
                        bucket["linked_losses"] += 1
                else:
                    bucket["blocked_count"] += 1
                    if not ev.get("outcome_linked"):
                        bucket["blocked_then_unknown"] += 1

            rows = []
            for gid, b in stats.items():
                losses = int(b["linked_losses"])
                wins = int(b["linked_wins"])
                placed = int(b["placed_count"])
                blocked = int(b["blocked_count"])
                # Heuristic labels — never auto-applied
                if placed >= 3 and losses > wins:
                    verdict = "may_be_saving_losses"
                elif blocked >= 5 and placed == 0:
                    verdict = "blocks_often_outcome_unknown"
                elif placed >= 3 and wins > losses:
                    verdict = "review_if_overfiltering"  # placed after this gate rare
                else:
                    verdict = "insufficient_sample"
                rows.append(
                    {
                        **b,
                        "label": DISPLAY_GATE_LABELS.get(gid, gid),
                        "verdict": verdict,
                        "auto_apply": False,
                        "requires_backtest_and_paper": True,
                    }
                )
            rows.sort(key=lambda r: (-int(r["blocked_count"]), -int(r["placed_count"])))
            return {
                "ok": True,
                "engine": self.name,
                "rule_version": GATE_RULE_VERSION,
                "event_count": len(self.events),
                "gates": rows,
                "auto_mutation_allowed": False,
                "note": (
                    "Gate effectiveness is diagnostic only — do not disable gates "
                    "from this view without Backtest + Paper on a new rule version."
                ),
            }

    def snapshot(self, *, limit: int = 40) -> dict[str, Any]:
        with self._lock:
            recent = list(reversed(self.events[-max(1, int(limit)) :]))
            return {
                "ok": True,
                "engine": self.name,
                "rule_version": GATE_RULE_VERSION,
                "event_count": len(self.events),
                "recent": deepcopy(recent),
                "effectiveness": self.effectiveness(),
                "auto_mutation_allowed": False,
                "note": "Gate Intelligence log · PASS/FAIL + data + rule version + outcome link",
            }


def setup_fingerprint_from_board(board: dict[str, Any]) -> str:
    return setup_fingerprint(
        symbol=str(board.get("symbol") or ""),
        side=str(board.get("side") or board.get("decision") or ""),
        family=str(board.get("family") or ""),
        blocking_gate=str(board.get("blocking_gate") or ""),
        rule_version=str(board.get("rule_version") or GATE_RULE_VERSION),
    )


def refresh_gate_intelligence(
    trade_decision: dict[str, Any],
    *,
    report: dict[str, Any] | None = None,
    ede: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Rebuild board onto trade_decision (mutates a shallow copy)."""
    td = dict(trade_decision or {})
    board = build_gate_intelligence(td, report=report, ede=ede)
    td["gate_intelligence"] = board
    return td
