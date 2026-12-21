"""Paper ledger with fee-aware PnL, 0.5% risk, and fixed 2R targets."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path

FEE_RATE = 0.0004  # taker each side


class PaperBook:
    def __init__(self, path: Path, capital: float = 300.0, risk_pct: float = 0.5, leverage: float = 3.0) -> None:
        self.path = path
        self.capital0 = capital
        self.risk_pct = risk_pct
        self.leverage = leverage
        self.lock = threading.Lock()
        self.state = {
            "cash": capital,
            "equity": capital,
            "open": [],
            "closed": [],
            "day_start_equity": capital,
            "day_key": time.strftime("%Y-%m-%d"),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():
            try:
                self.state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except Exception:
                pass

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    def _roll_day(self) -> None:
        key = time.strftime("%Y-%m-%d")
        if self.state.get("day_key") != key:
            self.state["day_key"] = key
            self.state["day_start_equity"] = float(self.state.get("equity") or self.capital0)

    def mark(self, prices: dict[str, float]) -> list[dict]:
        closed_now = []
        with self.lock:
            self._roll_day()
            still = []
            for pos in self.state["open"]:
                px = float(prices.get(pos["symbol"]) or pos.get("mark") or pos["entry"])
                pos["mark"] = px
                hit = None
                if pos["side"] == "LONG":
                    if px <= pos["stop"]:
                        hit = "SL"
                    elif px >= pos["take"]:
                        hit = "TP"
                else:
                    if px >= pos["stop"]:
                        hit = "SL"
                    elif px <= pos["take"]:
                        hit = "TP"
                if hit:
                    closed_now.append(self._close_locked(pos, px, hit))
                else:
                    still.append(pos)
            self.state["open"] = still
            self._revalue()
            self.save()
        return closed_now

    def open_trade(self, signal: dict, max_open: int = 3, daily_loss_pct: float = 2.0) -> dict | None:
        with self.lock:
            self._roll_day()
            if any(p["symbol"] == signal["symbol"] for p in self.state["open"]):
                return None
            if len(self.state["open"]) >= max_open:
                return None
            start = float(self.state.get("day_start_equity") or self.capital0)
            eq = float(self.state.get("equity") or self.capital0)
            if start > 0 and (start - eq) / start * 100 >= daily_loss_pct:
                return None
            entry = float(signal["entry"])
            stop = float(signal["stop"])
            risk_usdt = eq * (self.risk_pct / 100.0)
            sl_dist = abs(entry - stop)
            if sl_dist <= 0 or entry <= 0:
                return None
            qty = risk_usdt / sl_dist
            notional = qty * entry
            margin = notional / self.leverage
            fee = notional * FEE_RATE
            if margin + fee > float(self.state["cash"]):
                return None
            pos = {
                "id": f"{signal['symbol']}-{int(time.time())}",
                "symbol": signal["symbol"],
                "side": signal["side"],
                "entry": entry,
                "stop": stop,
                "take": float(signal["take"]),
                "qty": qty,
                "margin": margin,
                "notional": notional,
                "risk_usdt": risk_usdt,
                "rr": float(signal.get("rr") or 2),
                "opened_at": int(time.time()),
                "mark": entry,
                "reason": signal.get("reason") or "",
            }
            self.state["cash"] = float(self.state["cash"]) - margin - fee
            self.state["open"].append(pos)
            self._revalue()
            self.save()
            return pos

    def _close_locked(self, pos: dict, px: float, why: str) -> dict:
        qty = float(pos["qty"])
        entry = float(pos["entry"])
        if pos["side"] == "LONG":
            gross = (px - entry) * qty
        else:
            gross = (entry - px) * qty
        fee = (qty * px) * FEE_RATE
        pnl = gross - fee
        self.state["cash"] = float(self.state["cash"]) + float(pos["margin"]) + pnl
        rec = {
            **pos,
            "exit": px,
            "closed_at": int(time.time()),
            "why": why,
            "pnl": round(pnl, 4),
            "r_multiple": round(pnl / float(pos["risk_usdt"]), 3) if pos.get("risk_usdt") else 0,
        }
        self.state["closed"].append(rec)
        self.state["closed"] = self.state["closed"][-400:]
        return rec

    def close_symbol(self, symbol: str, px: float, why: str = "MANUAL") -> dict | None:
        with self.lock:
            for i, pos in enumerate(self.state["open"]):
                if pos["symbol"] == symbol:
                    rec = self._close_locked(pos, px, why)
                    self.state["open"].pop(i)
                    self._revalue()
                    self.save()
                    return rec
        return None

    def _revalue(self) -> None:
        unreal = 0.0
        used = 0.0
        for pos in self.state["open"]:
            px = float(pos.get("mark") or pos["entry"])
            qty = float(pos["qty"])
            if pos["side"] == "LONG":
                unreal += (px - float(pos["entry"])) * qty
            else:
                unreal += (float(pos["entry"]) - px) * qty
            used += float(pos["margin"])
        cash = float(self.state["cash"])
        self.state["unrealized"] = round(unreal, 4)
        self.state["used_margin"] = round(used, 4)
        self.state["equity"] = round(cash + used + unreal, 4)

    def stats(self) -> dict:
        closed = list(self.state.get("closed") or [])
        wins = [t for t in closed if float(t.get("pnl") or 0) > 0]
        losses = [t for t in closed if float(t.get("pnl") or 0) <= 0]
        gp = sum(float(t["pnl"]) for t in wins)
        gl = abs(sum(float(t["pnl"]) for t in losses))
        pf = (gp / gl) if gl > 0 else (gp if gp > 0 else 0)
        wr = (len(wins) / len(closed) * 100) if closed else 0
        avg_r = (sum(float(t.get("r_multiple") or 0) for t in closed) / len(closed)) if closed else 0
        return {
            "trades": len(closed),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(wr, 1),
            "profit_factor": round(pf, 2),
            "avg_r": round(avg_r, 2),
            "realized": round(sum(float(t.get("pnl") or 0) for t in closed), 4),
        }

    def snapshot(self) -> dict:
        with self.lock:
            self._revalue()
            return {
                "cash": round(float(self.state["cash"]), 4),
                "equity": round(float(self.state["equity"]), 4),
                "unrealized": self.state.get("unrealized", 0),
                "used_margin": self.state.get("used_margin", 0),
                "open": list(self.state["open"]),
                "closed": list(self.state["closed"][-50:]),
                "stats": self.stats(),
                "risk_pct": self.risk_pct,
                "leverage": self.leverage,
                "rr_target": 2.0,
            }
