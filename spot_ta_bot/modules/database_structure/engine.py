"""PRD §18 — Database Structure engine (schema coverage + hard rules)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from spot_ta_bot.db.postgres import PostgresStore
from spot_ta_bot.modules.database_structure.catalog import (
    HARD_RULES,
    IMMUTABLE_EXECUTION_TABLES,
    INDICATOR_CALC_VERSION,
    REQUIRED_TABLES,
    full_catalog,
)


class DatabaseStructureEngine:
    name = "Database Structure"
    engine_id = "database_structure_engine"
    section = "18_database_structure"

    def __init__(self, pg: PostgresStore | None = None) -> None:
        self.pg = pg or PostgresStore()

    def schema_path(self) -> Path:
        return Path(__file__).resolve().parents[2] / "db" / "schema.sql"

    def schema_declares_required_tables(self) -> dict[str, Any]:
        text = self.schema_path().read_text(encoding="utf-8")
        present = {
            name: f"CREATE TABLE IF NOT EXISTS {name}" in text for name in REQUIRED_TABLES
        }
        return {
            "ok": all(present.values()),
            "present": present,
            "missing": [k for k, v in present.items() if not v],
            "count": sum(1 for v in present.values() if v),
            "required": len(REQUIRED_TABLES),
        }

    def schema_declares_immutability_guards(self) -> dict[str, Any]:
        text = self.schema_path().read_text(encoding="utf-8")
        return {
            "ok": (
                "forbid_exchange_execution_overwrite" in text
                and "trg_trade_fills_immutable" in text
                and "trg_trade_orders_immutable" in text
                and "never overwrite actual exchange execution records" in text.lower()
            ),
            "tables": list(IMMUTABLE_EXECUTION_TABLES),
        }

    def schema_declares_decimal_and_utc(self) -> dict[str, Any]:
        text = self.schema_path().read_text(encoding="utf-8")
        return {
            "ok": "NUMERIC(36, 18)" in text and "TIMESTAMPTZ" in text,
            "decimal_policy": "numeric_36_18",
            "timestamp_policy": "timestamptz_utc",
        }

    def schema_declares_reproducibility(self) -> dict[str, Any]:
        text = self.schema_path().read_text(encoding="utf-8")
        return {
            "ok": (
                "source_candle_time" in text
                and "indicator_calc_version" in text
            ),
            "indicator_calc_version_default": INDICATOR_CALC_VERSION,
        }

    def evaluate(self) -> dict[str, Any]:
        tables = self.schema_declares_required_tables()
        immut = self.schema_declares_immutability_guards()
        decimal_utc = self.schema_declares_decimal_and_utc()
        repro = self.schema_declares_reproducibility()
        live = self.pg.prd18_table_status() if self.pg.enabled else {"ok": False, "skipped": True}
        ok = bool(tables["ok"] and immut["ok"] and decimal_utc["ok"] and repro["ok"])
        return {
            "ok": ok,
            "section": self.section,
            "engine": self.engine_id,
            "required_tables": list(REQUIRED_TABLES),
            "schema_tables": tables,
            "immutability": immut,
            "decimal_and_utc": decimal_utc,
            "reproducibility": repro,
            "live_postgres": live,
            "hard_rules": list(HARD_RULES),
            "indicator_calc_version": INDICATOR_CALC_VERSION,
            "note": (
                "PostgreSQL durable schema for Spot TA. "
                "Financial amounts use NUMERIC. UTC TIMESTAMPTZ. "
                "Never overwrite actual exchange execution records."
            ),
        }

    def status(self) -> dict[str, Any]:
        return {
            "engine": self.engine_id,
            "ok": True,
            "section": self.section,
            "catalog": full_catalog(),
            "evaluate": self.evaluate(),
        }

    def admin_overview(self) -> dict[str, Any]:
        cat = full_catalog()
        ev = self.evaluate()
        return {
            "ok": True,
            "module": "database_structure",
            "section": self.section,
            "title": "Database Structure",
            "engine": "postgresql",
            "required_tables": cat["required_tables"],
            "table_count": cat["table_count"],
            "groups": cat["groups"],
            "hard_rules": cat["hard_rules"],
            "reproducibility": cat["reproducibility"],
            "immutability": cat["immutability"],
            "financial_numeric_columns": cat["financial_numeric_columns"],
            "timestamp_policy": cat["timestamp_policy"],
            "decimal_policy": cat["decimal_policy"],
            "coverage": ev,
            "postgres": self.pg.health(),
            "features": [
                "postgresql",
                "25_required_tables",
                "numeric_decimal_financials",
                "timestamptz_utc",
                "source_candle_timestamp",
                "indicator_calc_version",
                "immutable_exchange_execution_records",
            ],
            "hard_rule": "never_overwrite_actual_exchange_execution_records",
            "note": (
                "Use PostgreSQL. All financial records use appropriate decimal precision. "
                "Use UTC timestamps internally. Store source candle timestamp and "
                "indicator calculation version for reproducibility. "
                "Never overwrite actual exchange execution records."
            ),
        }
