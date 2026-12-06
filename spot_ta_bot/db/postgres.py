"""PostgreSQL durable store (Architecture C + PRD §18)."""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from spot_ta_bot.modules.database_structure.catalog import (
    INDICATOR_CALC_VERSION,
    REQUIRED_TABLES,
)

# Legacy Architecture C objects + §18 required tables
DATABASE_OBJECTS: tuple[str, ...] = (
    "postgresql",
    *REQUIRED_TABLES,
    # legacy compat writers
    "candles",
    "signals",
    "orders",
    "trades",
    "strategy_config",
    "audit_logs",
)

_LEGACY_RECENT = frozenset(
    {"candles", "signals", "orders", "trades", "audit_logs", "strategy_config"}
)
_PRD18_RECENT = frozenset(REQUIRED_TABLES)


def _utc_from_ms(ms: int | float) -> datetime:
    return datetime.fromtimestamp(float(ms) / 1000.0, tz=timezone.utc)


def _dec(v: Any) -> Decimal:
    if v is None:
        return Decimal("0")
    return Decimal(str(v))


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
        self.audit("system", "schema_migrate", {"objects": list(DATABASE_OBJECTS), "section": "18_database_structure"})
        self.insert_admin_activity("system", "database", "schema_migrate", {"table_count": len(REQUIRED_TABLES)})
        return {"ok": True, "objects": list(DATABASE_OBJECTS), "required_tables": list(REQUIRED_TABLES)}

    def prd18_table_status(self) -> dict[str, Any]:
        if not self.connect() or self._conn is None:
            return {"ok": False, "error": self.last_error or "not_connected", "tables": {}}
        tables: dict[str, dict[str, Any]] = {}
        missing: list[str] = []
        try:
            with self._conn.cursor() as cur:
                for t in REQUIRED_TABLES:
                    cur.execute(
                        """
                        SELECT EXISTS (
                          SELECT 1 FROM information_schema.tables
                          WHERE table_schema='public' AND table_name=%s
                        )
                        """,
                        (t,),
                    )
                    exists = bool(cur.fetchone()[0])
                    count = None
                    if exists:
                        cur.execute(f"SELECT COUNT(*) FROM {t}")
                        count = int(cur.fetchone()[0])
                    else:
                        missing.append(t)
                    tables[t] = {"exists": exists, "rows": count}
            return {
                "ok": not missing,
                "missing": missing,
                "present_count": len(REQUIRED_TABLES) - len(missing),
                "required_count": len(REQUIRED_TABLES),
                "tables": tables,
            }
        except Exception as exc:  # noqa: BLE001
            self.last_error = str(exc)
            return {"ok": False, "error": self.last_error, "tables": tables}

    def health(self) -> dict[str, Any]:
        ok = self.connect()
        tables: dict[str, int] = {}
        prd18: dict[str, Any] = {}
        if ok and self._conn is not None:
            try:
                with self._conn.cursor() as cur:
                    for t in ("candles", "signals", "orders", "trades", "strategy_config", "audit_logs"):
                        try:
                            cur.execute(f"SELECT COUNT(*) FROM {t}")
                            tables[t] = int(cur.fetchone()[0])
                        except Exception:  # noqa: BLE001
                            tables[t] = -1
                prd18 = self.prd18_table_status()
            except Exception as exc:  # noqa: BLE001
                self.last_error = str(exc)
                ok = False
        return {
            "ok": ok,
            "enabled": self.enabled,
            "error": self.last_error or None,
            "tables": tables,
            "prd18": prd18,
            "objects": list(DATABASE_OBJECTS),
            "required_tables": list(REQUIRED_TABLES),
            "section": "18_database_structure",
        }

    # ------------------------------------------------------------------ legacy
    def upsert_candles(self, symbol: str, interval: str, candles: list[dict[str, float]]) -> int:
        if not candles or not self.connect() or self._conn is None:
            return 0
        sql_legacy = """
            INSERT INTO candles (symbol, interval, open_time_ms, open, high, low, close, volume, quote_volume)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (symbol, interval, open_time_ms) DO UPDATE SET
              open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close,
              volume=EXCLUDED.volume, quote_volume=EXCLUDED.quote_volume
        """
        sql_v18 = """
            INSERT INTO market_candles (
              symbol, interval, open_time, open_time_ms, open, high, low, close, volume, quote_volume
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            ON CONFLICT (symbol, interval, open_time_ms) DO UPDATE SET
              open=EXCLUDED.open, high=EXCLUDED.high, low=EXCLUDED.low, close=EXCLUDED.close,
              volume=EXCLUDED.volume, quote_volume=EXCLUDED.quote_volume,
              open_time=EXCLUDED.open_time
        """
        rows_legacy = []
        rows_v18 = []
        for c in candles:
            if c.get("ts") is None:
                continue
            ms = int(c.get("ts") or 0)
            rows_legacy.append(
                (
                    symbol,
                    interval,
                    ms,
                    float(c["open"]),
                    float(c["high"]),
                    float(c["low"]),
                    float(c["close"]),
                    float(c["volume"]),
                    float(c.get("quote_volume") or 0),
                )
            )
            rows_v18.append(
                (
                    symbol,
                    interval,
                    _utc_from_ms(ms),
                    ms,
                    _dec(c["open"]),
                    _dec(c["high"]),
                    _dec(c["low"]),
                    _dec(c["close"]),
                    _dec(c["volume"]),
                    _dec(c.get("quote_volume") or 0),
                )
            )
        with self._conn.cursor() as cur:
            if rows_legacy:
                cur.executemany(sql_legacy, rows_legacy)
            if rows_v18:
                try:
                    cur.executemany(sql_v18, rows_v18)
                except Exception as exc:  # noqa: BLE001
                    self.last_error = f"market_candles:{exc}"
        return len(rows_legacy)

    def insert_signal(
        self,
        *,
        symbol: str,
        action: str,
        score: float | None,
        confidence: float | None,
        allow_trade: bool,
        confirmations: list,
        reasons: list,
        payload: dict | None = None,
        source_candle_time_ms: int | None = None,
        indicator_calc_version: str | None = None,
        interval: str | None = None,
    ) -> None:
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
            ms = source_candle_time_ms
            if ms is None and isinstance(payload, dict):
                ms = payload.get("candle_ts") or payload.get("source_candle_time_ms")
            try:
                cur.execute(
                    """
                    INSERT INTO trading_signals (
                      symbol, interval, action, score, confidence, allow_trade,
                      source_candle_time, source_candle_time_ms, indicator_calc_version,
                      confirmations, reasons, payload
                    ) VALUES (
                      %s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb
                    )
                    """,
                    (
                        symbol,
                        interval,
                        action,
                        _dec(score) if score is not None else None,
                        _dec(confidence) if confidence is not None else None,
                        allow_trade,
                        _utc_from_ms(int(ms)) if ms is not None else None,
                        int(ms) if ms is not None else None,
                        indicator_calc_version or INDICATOR_CALC_VERSION,
                        json.dumps(confirmations),
                        json.dumps(reasons),
                        json.dumps(payload or {}),
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"trading_signals:{exc}"

    def insert_order_trade(self, fill: dict[str, Any]) -> None:
        """Legacy path + §18 append-only trade_orders/trade_fills.

        Exchange execution rows are marked immutable and must never be overwritten.
        """
        if not fill or not self.connect() or self._conn is None:
            return
        is_exchange = bool(fill.get("is_exchange_execution") or fill.get("mode") == "live")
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
            try:
                cur.execute(
                    """
                    INSERT INTO trade_orders (
                      client_order_id, exchange_order_id, symbol, side, order_type,
                      qty, price, status, mode, is_exchange_execution, immutable,
                      fee_usdt, reason, meta
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                    RETURNING id
                    """,
                    (
                        fill.get("client_order_id"),
                        fill.get("exchange_order_id") or fill.get("order_id"),
                        fill.get("symbol"),
                        fill.get("side"),
                        fill.get("order_type") or "MARKET",
                        _dec(fill.get("qty")),
                        _dec(fill.get("price")),
                        fill.get("status") or "FILLED",
                        fill.get("mode") or "simulation",
                        is_exchange,
                        is_exchange,
                        _dec(fill.get("fee") or 0),
                        fill.get("reason"),
                        json.dumps({k: fill.get(k) for k in ("stop_px", "take_px") if fill.get(k) is not None}),
                    ),
                )
                to_id = cur.fetchone()[0]
                cur.execute(
                    """
                    INSERT INTO trade_fills (
                      order_id, exchange_trade_id, exchange_order_id, symbol, side,
                      qty, price, quote_qty, fee_usdt, commission, commission_asset,
                      pnl_usdt, mode, is_exchange_execution, immutable, meta
                    ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                    """,
                    (
                        to_id,
                        fill.get("exchange_trade_id") or fill.get("trade_id"),
                        fill.get("exchange_order_id") or fill.get("order_id"),
                        fill.get("symbol"),
                        fill.get("side"),
                        _dec(fill.get("qty")),
                        _dec(fill.get("price")),
                        _dec(fill.get("quote_qty")) if fill.get("quote_qty") is not None else None,
                        _dec(fill.get("fee") or 0),
                        _dec(fill.get("commission") or fill.get("fee") or 0),
                        fill.get("commission_asset"),
                        _dec(fill.get("pnl") or 0),
                        fill.get("mode") or "simulation",
                        is_exchange,
                        is_exchange,
                        json.dumps({}),
                    ),
                )
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"trade_orders_fills:{exc}"

    def insert_indicator_value(
        self,
        *,
        symbol: str,
        interval: str,
        indicator_name: str,
        source_candle_time_ms: int,
        value: float | None = None,
        values_json: dict | None = None,
        indicator_calc_version: str | None = None,
    ) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO indicator_values (
                  symbol, interval, indicator_name,
                  source_candle_time, source_candle_time_ms, indicator_calc_version,
                  value, values_json
                ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb)
                ON CONFLICT (symbol, interval, indicator_name, source_candle_time_ms, indicator_calc_version)
                DO UPDATE SET value=EXCLUDED.value, values_json=EXCLUDED.values_json
                """,
                (
                    symbol,
                    interval,
                    indicator_name,
                    _utc_from_ms(source_candle_time_ms),
                    int(source_candle_time_ms),
                    indicator_calc_version or INDICATOR_CALC_VERSION,
                    _dec(value) if value is not None else None,
                    json.dumps(values_json or {}),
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
            try:
                cur.execute(
                    """
                    INSERT INTO bot_settings (setting_key, setting_value, updated_at)
                    VALUES (%s, %s::jsonb, (NOW() AT TIME ZONE 'utc'))
                    ON CONFLICT (setting_key) DO UPDATE
                      SET setting_value=EXCLUDED.setting_value,
                          updated_at=(NOW() AT TIME ZONE 'utc')
                    """,
                    (key, json.dumps(value)),
                )
            except Exception as exc:  # noqa: BLE001
                self.last_error = f"bot_settings:{exc}"

    def audit(self, actor: str, action: str, detail: dict[str, Any] | None = None) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                "INSERT INTO audit_logs (actor, action, detail) VALUES (%s,%s,%s::jsonb)",
                (actor, action, json.dumps(detail or {})),
            )

    def insert_security_audit(
        self,
        actor: str,
        action: str,
        *,
        outcome: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO security_audit_logs (actor, action, outcome, detail)
                VALUES (%s,%s,%s,%s::jsonb)
                """,
                (actor, action, outcome, json.dumps(detail or {})),
            )

    def insert_admin_activity(
        self,
        actor: str,
        module: str,
        action: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO admin_activity_logs (actor, module, action, detail)
                VALUES (%s,%s,%s,%s::jsonb)
                """,
                (actor, module, action, json.dumps(detail or {})),
            )

    def insert_system_health(
        self,
        component: str,
        ok: bool,
        *,
        latency_ms: float | None = None,
        detail: dict[str, Any] | None = None,
    ) -> None:
        if not self.connect() or self._conn is None:
            return
        with self._conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO system_health_logs (component, ok, latency_ms, detail)
                VALUES (%s,%s,%s,%s::jsonb)
                """,
                (component, ok, latency_ms, json.dumps(detail or {})),
            )

    def recent(self, table: str, limit: int = 20) -> list[dict[str, Any]]:
        allowed = _LEGACY_RECENT | _PRD18_RECENT
        if table not in allowed:
            return []
        if not self.connect() or self._conn is None:
            return []
        if table == "strategy_config":
            order = "updated_at DESC"
        elif table == "candles":
            order = "open_time_ms DESC"
        elif table == "market_candles":
            order = "open_time_ms DESC"
        elif table == "bot_settings":
            order = "updated_at DESC"
        elif table in {"daily_performance"}:
            order = "performance_date DESC"
        elif table in {"paper_trade_accounts", "market_symbols", "trading_strategies", "users", "admin_roles"}:
            order = "id DESC"
        else:
            order = "created_at DESC" if table in _PRD18_RECENT else "ts DESC"
            if table == "trade_fills":
                order = "fill_time DESC"
        with self._conn.cursor() as cur:
            cur.execute(
                f"SELECT row_to_json(t) FROM (SELECT * FROM {table} ORDER BY {order} LIMIT %s) t",
                (limit,),
            )
            return [row[0] for row in cur.fetchall()]
