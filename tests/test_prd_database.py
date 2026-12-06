"""PRD Architecture C — Database layer (+ §18 required tables)."""

from __future__ import annotations

from pathlib import Path

from spot_ta_bot.db.postgres import DATABASE_OBJECTS, PostgresStore
from spot_ta_bot.db.redis_store import RedisStore
from spot_ta_bot.db.service import DatabaseService
from spot_ta_bot.modules.database_structure import REQUIRED_TABLES


def test_database_objects_include_required_stores() -> None:
    objs = set(DATABASE_OBJECTS)
    assert "postgresql" in objs
    assert "candles" in objs
    assert "signals" in objs
    assert "orders" in objs
    assert "trades" in objs
    assert "strategy_config" in objs
    assert "audit_logs" in objs
    for t in REQUIRED_TABLES:
        assert t in objs


def test_schema_sql_defines_all_tables() -> None:
    schema = Path("spot_ta_bot/db/schema.sql").read_text(encoding="utf-8")
    for table in ("candles", "signals", "orders", "trades", "strategy_config", "audit_logs"):
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema
    for table in REQUIRED_TABLES:
        assert f"CREATE TABLE IF NOT EXISTS {table}" in schema


def test_stores_disabled_without_urls(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("POSTGRES_DSN", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    pg = PostgresStore(dsn="")
    rd = RedisStore(url="")
    assert pg.enabled is False
    assert rd.enabled is False
    assert pg.health()["ok"] is False
    assert rd.health()["ok"] is False


def test_database_service_health_shape(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("REDIS_URL", raising=False)
    svc = DatabaseService()
    h = svc.health()
    assert "postgres" in h and "redis" in h
    assert h.get("section") == "18_database_structure"
    assert set(h["objects"]) >= {
        "postgresql",
        "redis",
        "candles",
        "signals",
        "orders",
        "trades",
        "strategy_config",
        "audit_logs",
        *REQUIRED_TABLES,
    }
