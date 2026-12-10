"""Audit Engine — decision & action history."""

from __future__ import annotations

from typing import Any

from ai_futures_pro.security.redact import sanitize_mapping
from ai_futures_pro.storage.db import PostgresStore, SqliteStore


class AuditEngine:
    name = "audit_engine"

    def __init__(self, store: SqliteStore | PostgresStore):
        self.store = store

    def log_action(self, kind: str, payload: dict[str, Any], symbol: str | None = None) -> None:
        safe = sanitize_mapping(payload if isinstance(payload, dict) else {"value": payload})
        self.store.write_audit(kind, safe if isinstance(safe, dict) else {"value": safe}, symbol=symbol)

    def log_decision(self, report: dict[str, Any]) -> None:
        safe = sanitize_mapping(report if isinstance(report, dict) else {"value": report})
        if not isinstance(safe, dict):
            safe = {"value": safe}
        self.store.write_decision(
            symbol=str(report.get("symbol") or "?"),
            decision=str(report.get("decision") or "WAIT"),
            score=float(report.get("score") or 0),
            payload=safe,
            timeframe=str(report.get("timeframe") or "15m"),
        )

    def history(self, limit: int = 50) -> dict[str, Any]:
        return {
            "audit": self.store.recent_audit(limit),
            "decisions": self.store.recent_decisions(limit),
            "stats": self.store.stats(),
        }
