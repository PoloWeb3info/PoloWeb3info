"""PRD §18 — Database Structure."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from spot_ta_bot.admin.panel import app
from spot_ta_bot.db.postgres import DATABASE_OBJECTS, PostgresStore
from spot_ta_bot.modules.database_structure import (
    HARD_RULES,
    INDICATOR_CALC_VERSION,
    REQUIRED_TABLES,
    DatabaseStructureEngine,
    full_catalog,
)


def test_required_tables_count_and_names() -> None:
    assert len(REQUIRED_TABLES) == 25
    assert REQUIRED_TABLES[0] == "users"
    assert REQUIRED_TABLES[-1] == "admin_activity_logs"
    assert "trade_orders" in REQUIRED_TABLES
    assert "trade_fills" in REQUIRED_TABLES
    assert "indicator_values" in REQUIRED_TABLES


def test_catalog_hard_rules() -> None:
    cat = full_catalog()
    assert cat["table_count"] == 25
    assert cat["engine"] == "postgresql"
    assert "never_overwrite_actual_exchange_execution_records" in cat["hard_rules"]
    assert cat["reproducibility"]["indicator_calc_version_default"] == INDICATOR_CALC_VERSION
    for rule in HARD_RULES:
        assert rule in cat["hard_rules"]


def test_schema_sql_defines_all_required_tables() -> None:
    schema = Path("spot_ta_bot/db/schema.sql").read_text(encoding="utf-8")
    for table in REQUIRED_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema, table
    assert "NUMERIC(36, 18)" in schema
    assert "TIMESTAMPTZ" in schema
    assert "source_candle_time" in schema
    assert "indicator_calc_version" in schema
    assert "forbid_exchange_execution_overwrite" in schema


def test_database_objects_include_prd18() -> None:
    objs = set(DATABASE_OBJECTS)
    assert "postgresql" in objs
    for t in REQUIRED_TABLES:
        assert t in objs


def test_engine_evaluate_schema_coverage() -> None:
    eng = DatabaseStructureEngine(PostgresStore(dsn=""))
    snap = eng.evaluate()
    assert snap["ok"] is True
    assert snap["section"] == "18_database_structure"
    assert snap["schema_tables"]["ok"] is True
    assert snap["schema_tables"]["count"] == 25
    assert snap["immutability"]["ok"] is True
    assert snap["decimal_and_utc"]["ok"] is True
    assert snap["reproducibility"]["ok"] is True


def test_admin_database_structure_routes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    client = TestClient(app)
    headers = {"X-Admin-Password": "change-me"}
    r = client.get("/api/admin/database-structure/", headers=headers)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["section"] == "18_database_structure"
    assert body["table_count"] == 25
    assert body["coverage"]["schema_tables"]["ok"] is True
    assert body["hard_rule"] == "never_overwrite_actual_exchange_execution_records"

    cat = client.get("/api/admin/database-structure/catalog", headers=headers).json()
    assert len(cat["required_tables"]) == 25

    cov = client.get("/api/admin/database-structure/coverage", headers=headers).json()
    assert cov["evaluate"]["ok"] is True


def test_admin_database_module_exposes_prd18(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STATUS_PATH", str(tmp_path / "status.json"))
    monkeypatch.setenv("ADMIN_PASSWORD", "change-me")
    (tmp_path / "status.json").write_text("{}", encoding="utf-8")
    client = TestClient(app)
    body = client.get("/api/admin/database/", headers={"X-Admin-Password": "change-me"}).json()
    assert body["ok"] is True
    assert body["prd18"]["table_count"] == 25
    assert "never overwrite actual exchange execution records" in " ".join(body["requirements"]).lower()
