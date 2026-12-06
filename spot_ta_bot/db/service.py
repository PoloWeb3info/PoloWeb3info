"""Database service facade — Postgres + Redis coordination."""

from __future__ import annotations

from typing import Any

from spot_ta_bot.db.postgres import PostgresStore
from spot_ta_bot.db.redis_store import RedisStore
from spot_ta_bot.modules.database_structure.catalog import REQUIRED_TABLES
from spot_ta_bot.modules.strategy_controls import load_controls


class DatabaseService:
    def __init__(self) -> None:
        self.pg = PostgresStore()
        self.redis = RedisStore()
        self._migrated = False
        self._last_signal_fp = ""
        self._fills_seen = 0

    def startup(self) -> dict[str, Any]:
        pg_mig = {"ok": False, "skipped": True}
        if self.pg.enabled:
            pg_mig = self.pg.migrate()
            self._migrated = bool(pg_mig.get("ok"))
            # seed strategy config from controls
            try:
                self.pg.upsert_strategy_config("controls", load_controls().as_dict())
            except Exception:  # noqa: BLE001
                pass
        token = self.redis.acquire_lock("bot_startup", ttl_sec=15)
        if token:
            self.redis.enqueue_job("system", {"event": "bot_startup"})
            self.redis.release_lock("bot_startup", token)
        self.redis.heartbeat("spot-ta-bot")
        return {
            "postgres": self.pg.health(),
            "redis": self.redis.health(),
            "migrate": pg_mig,
        }

    def persist_cycle(self, status: dict[str, Any]) -> dict[str, Any]:
        symbol = status.get("symbol") or "BTC/USDT"
        interval = "5m"
        wrote = {"candles": 0, "signal": False, "fills": 0, "redis": False}

        # Redis temp market data + heartbeat / job coordination
        market = status.get("market") or {}
        ticker = {"last": status.get("price"), **(status.get("analytics") and {} or {})}
        # prefer richer ticker if present in nested places
        book = market.get("order_book") or {}
        try:
            self.redis.cache_market(symbol, ticker={"last": status.get("price")}, book=book)
            self.redis.heartbeat("spot-ta-bot")
            # light coordination job each N cycles
            if int(status.get("cycle") or 0) % 12 == 0:
                self.redis.enqueue_job("market_scan", {"symbol": symbol, "cycle": status.get("cycle")})
            wrote["redis"] = self.redis.health().get("ok") is True
        except Exception:  # noqa: BLE001
            pass

        # Postgres durable writes
        try:
            # candles from backend market data are not always in status; optional key
            candles = status.get("_candles_for_db") or []
            if candles:
                # store last 50 only for durability pressure
                wrote["candles"] = self.pg.upsert_candles(symbol, interval, candles[-50:])

            sig = status.get("signal") or {}
            fp = f"{symbol}:{sig.get('action')}:{sig.get('score')}:{tuple(sig.get('confirmations') or ())}"
            if fp != self._last_signal_fp and sig:
                self.pg.insert_signal(
                    symbol=symbol,
                    action=str(sig.get("action") or "hold"),
                    score=sig.get("score"),
                    confidence=sig.get("confidence"),
                    allow_trade=bool(sig.get("allow_trade")),
                    confirmations=list(sig.get("confirmations") or []),
                    reasons=list(sig.get("reasons") or []),
                    payload={"cycle": status.get("cycle"), "price": status.get("price")},
                )
                self._last_signal_fp = fp
                wrote["signal"] = True
                self.pg.audit("signal_engine", "signal_recorded", {"symbol": symbol, "action": sig.get("action")})

            fills = ((status.get("analytics") or {}).get("recent_fills")) or []
            if len(fills) > self._fills_seen:
                for fill in fills[self._fills_seen :]:
                    self.pg.insert_order_trade(fill)
                    wrote["fills"] += 1
                    self.pg.audit("execution", "fill_recorded", {"side": fill.get("side"), "symbol": fill.get("symbol")})
                self._fills_seen = len(fills)

            # strategy config snapshot occasionally
            if int(status.get("cycle") or 0) % 20 == 1:
                self.pg.upsert_strategy_config("controls", status.get("strategy_controls") or {})
        except Exception as exc:  # noqa: BLE001
            wrote["error"] = str(exc)
        return wrote

    def health(self) -> dict[str, Any]:
        return {
            "ok": True,
            "section": "18_database_structure",
            "postgres": self.pg.health(),
            "redis": self.redis.health(),
            "required_tables": list(REQUIRED_TABLES),
            "objects": [
                "postgresql",
                "redis",
                *REQUIRED_TABLES,
                "candles",
                "signals",
                "orders",
                "trades",
                "strategy_config",
                "audit_logs",
            ],
        }
