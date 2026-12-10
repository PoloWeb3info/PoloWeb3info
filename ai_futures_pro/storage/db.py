"""Trade & analysis database — SQLite default; Postgres when DATABASE_URL set.

Resource note: on a 2GB droplet SQLite avoids a second heavyweight process.
Schema is shared so Postgres can be swapped in without rewriting engines.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS audit_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  kind TEXT NOT NULL,
  symbol TEXT,
  payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  symbol TEXT NOT NULL,
  timeframe TEXT,
  decision TEXT NOT NULL,
  score REAL,
  payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
  id TEXT PRIMARY KEY,
  symbol TEXT NOT NULL,
  side TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL,
  updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit_log(ts);
CREATE INDEX IF NOT EXISTS idx_decisions_ts ON decisions(ts);
"""


class SqliteStore:
    backend = "sqlite"

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            str(path), check_same_thread=False, timeout=30.0
        )
        # Stable + fast local store: WAL, busy wait, sane sync
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA busy_timeout=5000;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._conn.execute("PRAGMA temp_store=MEMORY;")
        self._conn.execute("PRAGMA foreign_keys=ON;")
        self._conn.executescript(SCHEMA)
        self._conn.commit()
        # Step 8.2 — restricted DB file access (owner read/write only)
        try:
            os.chmod(path, 0o600)
            for suffix in ("-wal", "-shm"):
                side = Path(str(path) + suffix)
                if side.exists():
                    os.chmod(side, 0o600)
        except OSError:
            pass

    def write_audit(self, kind: str, payload: dict[str, Any], symbol: str | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log(ts, kind, symbol, payload) VALUES (?,?,?,?)",
                (time.time(), kind, symbol, json.dumps(payload, default=str)),
            )
            self._conn.commit()

    def write_decision(
        self,
        symbol: str,
        decision: str,
        score: float,
        payload: dict[str, Any],
        timeframe: str = "15m",
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO decisions(ts, symbol, timeframe, decision, score, payload) "
                "VALUES (?,?,?,?,?,?)",
                (
                    time.time(),
                    symbol,
                    timeframe,
                    decision,
                    score,
                    json.dumps(payload, default=str),
                ),
            )
            self._conn.commit()

    def upsert_position(self, pos_id: str, symbol: str, side: str, status: str, payload: dict) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO positions(id, symbol, side, status, payload, updated_at) "
                "VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status, "
                "payload=excluded.payload, updated_at=excluded.updated_at",
                (pos_id, symbol, side, status, json.dumps(payload, default=str), time.time()),
            )
            self._conn.commit()

    def list_open_positions(self) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT id, symbol, side, status, payload, updated_at "
                "FROM positions WHERE status='open' ORDER BY updated_at DESC"
            )
            rows = cur.fetchall()
        out = []
        for pos_id, symbol, side, status, payload, updated_at in rows:
            body = json.loads(payload) if isinstance(payload, str) else (payload or {})
            if not isinstance(body, dict):
                body = {}
            body.setdefault("id", pos_id)
            body.setdefault("symbol", symbol)
            body.setdefault("side", side)
            body.setdefault("status", status)
            body["updated_at"] = updated_at
            out.append(body)
        return out

    def recent_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, kind, symbol, payload FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            rows = cur.fetchall()
        out = []
        for ts, kind, symbol, payload in rows:
            out.append(
                {
                    "ts": ts,
                    "kind": kind,
                    "symbol": symbol,
                    "payload": json.loads(payload),
                }
            )
        return out

    def recent_decisions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT ts, symbol, timeframe, decision, score, payload "
                "FROM decisions ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            rows = cur.fetchall()
        return [
            {
                "ts": ts,
                "symbol": symbol,
                "timeframe": tf,
                "decision": decision,
                "score": score,
                "payload": json.loads(payload),
            }
            for ts, symbol, tf, decision, score, payload in rows
        ]

    def stats(self) -> dict[str, Any]:
        with self._lock:
            a = self._conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]
            d = self._conn.execute("SELECT COUNT(*) FROM decisions").fetchone()[0]
            p = self._conn.execute(
                "SELECT COUNT(*) FROM positions WHERE status='open'"
            ).fetchone()[0]
        return {"backend": self.backend, "path": str(self.path), "audit": a, "decisions": d, "open_positions": p}

    def close(self) -> None:
        with self._lock:
            try:
                if getattr(self, "_conn", None) is not None:
                    self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None


class PostgresStore:
    """Optional Postgres — same method surface as SqliteStore."""

    backend = "postgres"

    def __init__(self, dsn: str):
        import psycopg  # type: ignore

        self._dsn = dsn
        self._lock = threading.Lock()
        self._conn = psycopg.connect(dsn)
        with self._conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_log (
                  id BIGSERIAL PRIMARY KEY,
                  ts DOUBLE PRECISION NOT NULL,
                  kind TEXT NOT NULL,
                  symbol TEXT,
                  payload JSONB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS decisions (
                  id BIGSERIAL PRIMARY KEY,
                  ts DOUBLE PRECISION NOT NULL,
                  symbol TEXT NOT NULL,
                  timeframe TEXT,
                  decision TEXT NOT NULL,
                  score DOUBLE PRECISION,
                  payload JSONB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS positions (
                  id TEXT PRIMARY KEY,
                  symbol TEXT NOT NULL,
                  side TEXT NOT NULL,
                  status TEXT NOT NULL,
                  payload JSONB NOT NULL,
                  updated_at DOUBLE PRECISION NOT NULL
                );
                """
            )
        self._conn.commit()

    def write_audit(self, kind: str, payload: dict[str, Any], symbol: str | None = None) -> None:
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO audit_log(ts, kind, symbol, payload) VALUES (%s,%s,%s,%s)",
                    (time.time(), kind, symbol, json.dumps(payload, default=str)),
                )
            self._conn.commit()

    def write_decision(
        self,
        symbol: str,
        decision: str,
        score: float,
        payload: dict[str, Any],
        timeframe: str = "15m",
    ) -> None:
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO decisions(ts, symbol, timeframe, decision, score, payload) "
                    "VALUES (%s,%s,%s,%s,%s,%s)",
                    (
                        time.time(),
                        symbol,
                        timeframe,
                        decision,
                        score,
                        json.dumps(payload, default=str),
                    ),
                )
            self._conn.commit()

    def upsert_position(self, pos_id: str, symbol: str, side: str, status: str, payload: dict) -> None:
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO positions(id, symbol, side, status, payload, updated_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s) "
                    "ON CONFLICT(id) DO UPDATE SET status=EXCLUDED.status, "
                    "payload=EXCLUDED.payload, updated_at=EXCLUDED.updated_at",
                    (pos_id, symbol, side, status, json.dumps(payload, default=str), time.time()),
                )
            self._conn.commit()

    def list_open_positions(self) -> list[dict[str, Any]]:
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute(
                    "SELECT id, symbol, side, status, payload, updated_at "
                    "FROM positions WHERE status='open' ORDER BY updated_at DESC"
                )
                rows = cur.fetchall()
        out = []
        for pos_id, symbol, side, status, payload, updated_at in rows:
            if isinstance(payload, str):
                payload = json.loads(payload)
            body = payload if isinstance(payload, dict) else {}
            body.setdefault("id", pos_id)
            body.setdefault("symbol", symbol)
            body.setdefault("side", side)
            body.setdefault("status", status)
            body["updated_at"] = updated_at
            out.append(body)
        return out

    def recent_audit(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute(
                    "SELECT ts, kind, symbol, payload FROM audit_log ORDER BY id DESC LIMIT %s",
                    (limit,),
                )
                rows = cur.fetchall()
        out = []
        for ts, kind, symbol, payload in rows:
            if isinstance(payload, str):
                payload = json.loads(payload)
            out.append({"ts": ts, "kind": kind, "symbol": symbol, "payload": payload})
        return out

    def recent_decisions(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute(
                    "SELECT ts, symbol, timeframe, decision, score, payload "
                    "FROM decisions ORDER BY id DESC LIMIT %s",
                    (limit,),
                )
                rows = cur.fetchall()
        out = []
        for ts, symbol, tf, decision, score, payload in rows:
            if isinstance(payload, str):
                payload = json.loads(payload)
            out.append(
                {
                    "ts": ts,
                    "symbol": symbol,
                    "timeframe": tf,
                    "decision": decision,
                    "score": score,
                    "payload": payload,
                }
            )
        return out

    def stats(self) -> dict[str, Any]:
        with self._lock:
            with self._conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) FROM audit_log")
                a = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM decisions")
                d = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM positions WHERE status='open'")
                p = cur.fetchone()[0]
        return {"backend": self.backend, "audit": a, "decisions": d, "open_positions": p}

    def close(self) -> None:
        with self._lock:
            try:
                if getattr(self, "_conn", None) is not None:
                    self._conn.close()
            except Exception:  # noqa: BLE001
                pass
            self._conn = None


def build_store(data_dir: Path, database_url: str = "") -> SqliteStore | PostgresStore:
    if database_url.startswith("postgres"):
        try:
            return PostgresStore(database_url)
        except Exception:  # noqa: BLE001
            pass
    return SqliteStore(data_dir / "ai_futures_pro.sqlite3")
