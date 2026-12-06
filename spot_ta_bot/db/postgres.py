"""PostgreSQL durable store (Architecture C)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

DATABASE_OBJECTS: tuple[str, ...] = (
    "postgresql",
    "candles",
    "signals",
    "orders",
    "trades",
    "strategy_config",
    "audit_logs",
)


class PostgresStore:
    def __init__(self, dsn: str | None = None) -> None:
        self.dsn = dsn or os.getenv("DATABASE_URL") or os.getenv("POSTGRES_DSN") or ""
        self._conn = None
        self.last_error = ""
        self.enabled = bool(self.dsn)

    def connect(self) -> bool:
        if not self.enabled:
            self.last_error = "DATABASE_URL_not_set"
            return False
        try:
            import psycopg2

            if self._conn is None or self._conn.closed:
                self._conn = psycopg2.connect(self.dsn)
                self._conn.autocommit = True
            self.last_error = ""
            return True
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            self._conn = None
            return False

    def migrate(self) -> dict[str, Any]:
        if not self.connect():
            return {"ok": False, "error": self.last_error}
        schema = (Path(__file__).with_name("schema.sql")).read_text(encoding="utf-8")
        assert self._conn is not None
        with self._conn.cursor() as cur:
            cur.execute(schema)
        self.audit("system", "schema_migrate", {"objects": list(DATABASE_OBJECTS)})
        return {"ok": True, "objects": list(DATABASE_OBJECTS)}

    def health(self) -> dict[str, Any]:
        ok = self.connect()
        tables: dict[str, int] = {}
        if ok and self._conn is not None:
            try:
                with self._conn.cursor() as cur:
                    for t in ("candles", "signals", "orders", "trades", "strategy_config", "audit_logs"):
                        cur.execute(f"SELECT COUNT(*) FROM {t}")
                        tables[t] = int(cur.fetchone()[0])
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                ok = False
        return {
            "ok": ok,
            "enabled": self.enabled,
            "error": self.last_error or None,
            "tables": tables,
            "objects": list(DATABASE_OBJECTS),
        }

    def upsert_candles(self, symbol: str, interval: str, candles: list[dict[str, float]]) -> int:
        if not candles or not self.connect() or self._conn is None:
            return 0
        sql = """
            INSERT INTO candles (symbol, interval, open_time_ms, open, high, low, close, volume, quote_volume)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (symbol, interval, open_time_ms) DO UPDATE SET
              open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close,
              volume=EXCLUDED.volume, quote_volume=EXCLUDED.quote_volume
        """
        rows = [
            (
                symbol,
                interval,
                int(c.get("ts") or 0),
                float(c["open"]),
                float(c["high"]),
                float(c["low"]),
                float(c["close"]),
                float(c["volume"]),
                float(c.get("quote_volume") or 0),
            )
            for c in candles
            if c.get("ts") is not None
        ]
        with self._conn.cursor() as cur:
            cur.executemany(sql, rows)
        return len(rows)

    def insert_signal(self, *, symbol: str, action: str, score: float | None, confidence: float | None,
                      allow_trade: bool, confirmations: list, reasons: list, payload: dict | None = None) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO signals (symbol, action, score, confidence, allow_trade, confirmations, reasons, payload)
                VALUES (%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb)
                """,
                (
                    symbol,
                    action,
                    score,
                    confidence,
                    allow_trade,
                    json.dumps(confirmations),
                    json.dumps(reasons),
                    json.dumps(payload or {}),
                ),
            )

    def insert_order_trade(self, fill: dict[str, Any]) -> None:
        if not fill or not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO orders (symbol, side, order_type, qty, price, fee_usdt, mode, status, reason, meta)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb) RETURNING id
                """,
                (
                    fill.get("symbol"),
                    fill.get("side"),
                    "market",
                    float(fill.get("qty") or 0),
                    float(fill.get("price") or 0),
                    float(fill.get("fee") or 0),
                    fill.get("mode") or "simulation",
                    "filled",
                    fill.get("reason"),
                    json.dumps({k: fill.get(k) for k in ("stop_px", "take_px") if fill.get(k) is not None}),
                ),
            )
            order_id = cur.fetchone()[0]
            cur.execute(
                """
                INSERT INTO trades (symbol, side, qty, price, fee_usdt, pnl_usdt, mode, reason, order_id, meta)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                """,
                (
                    fill.get("symbol"),
                    fill.get("side"),
                    float(fill.get("qty") or 0),
                    float(fill.get("price") or 0),
                    float(fill.get("fee") or 0),
                    float(fill.get("pnl") or 0),
                    fill.get("mode") or "simulation",
                    fill.get("reason"),
                    order_id,
                    json.dumps({}),
                ),
            )

    def upsert_strategy_config(self, key: str, value: dict[str, Any]) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO strategy_config (key, value, updated_at)
                VALUES (%s, %s::jsonb, NOW())
                ON CONFLICT (key) DO UPDATE SET value=EXCLUDED.value, updated_at=NOW()
                """,
                (key, json.dumps(value)),
            )

    def audit(self, actor: str, action: str, detail: dict[str, Any] | None = None) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO audit_logs (actor, action, detail) VALUES (%s,%s,%s::jsonb)",
                (actor, action, json.dumps(detail or {})),
            )

    def recent(self, table: str, limit: int = 20) -> list[dict[str, Any]]:
        if table not in {"candles", "signals", "orders", "trades", "audit_logs", "strategy_config"}:
            return []
        if not self.connect() or self._conn is None:
            return []
        order = "updated_at DESC" if table == "strategy_config" else "ts DESC" if table != "candles" else "open_time_ms DESC"
        with self._conn.cursor() as cur:
            cur.execute(f"SELECT row_to_json(t) FROM (SELECT * FROM {table} ORDER BY {order} LIMIT %s) t", (limit,))
            return [row[0] for row in cur.fetchall()]
