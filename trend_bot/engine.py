"""Keep the coin list, the chart, and open-position protection. No signal opens a trade."""

from __future__ import annotations

import json
import queue
import threading
import time
from pathlib import Path

from trend_bot.ban_guard import pause_message, paused
from trend_bot.binance import BinancePublic
from trend_bot.keys import KeyStore
from trend_bot.live import LiveBook
from trend_bot.orders import MIN_QUOTE
from trend_bot.signal_trade import SignalOrders, TradeLog, exit_dollars, side_trade_on, skip_reason, trade_switch_on
from trend_bot.volume_spike import DISPLAY_ONLY, SETTINGS, VolumeSpike, _analysis, chart_limit, chart_marks, expected_weight, history_marks

MOVERS_PER_SIDE = 50


class Engine:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self.keys = KeyStore(data_dir / "binance_keys.json")
        self.book = LiveBook(data_dir / "live.json")
        self.api = BinancePublic()
        self.lock = threading.Lock()
        self.scan_lock = threading.Lock()
        self.running = False
        self.thread: threading.Thread | None = None
        self.last_scan_at = 0
        self.last_error = ""
        self.api_ok = False
        self.coins: list[dict] = []
        self.selected = "BTCUSDT"
        self.scan_sec = 2
        self._sync_at = 0.0
        self._marks_at = 0.0
        self._chart_cache: dict[tuple[str, str], dict] = {}
        self.spike = VolumeSpike(data_dir, self.api)
        self.switch_path = data_dir / "trade_switch.json"
        self.sides_path = data_dir / "trade_sides.json"
        self.exits_path = data_dir / "trade_exits.json"
        self.book.exits_path = self.exits_path
        self.trade_log = TradeLog(data_dir / "signal_trades.jsonl")
        self.orders = SignalOrders(data_dir / "signal_orders.json", self.trade_log)
        self.trade_armed_coins: set[str] = set()
        self.trade_checked_at: dict[str, float] = {}
        self.trade_lock = threading.Lock()
        self.order_queue: queue.Queue = queue.Queue()
        self.order_thread: threading.Thread | None = None
        self.prepared: set[str] = set()
        self.prepare_skip: set[str] = set()
        self.stream_was_down = False
        self._feed_was_connected = False
        self._seen_reconnects = 0
        self._seen_connect_seq = 0
        self._message_armed: set[str] = set()
        self._seen_since_connect: set[str] = set()
        self._pending_first: set[str] = set()
        self._history_was_short: set[str] = set()
        self.book.prepared = self.prepared
        self.spike.on_signal = self._on_live_signal
        self.spike.feed.on_connect = self._on_stream_connect
        self.spike.after_check = self._after_stream_check
        inner = self.spike.feed.listener

        def _before_message(symbol, bar, closed, event_at=0.0):
            # Note the connection before this message can arm or trade.
            self._note_connect_edge()
            symbol = str(symbol or "").upper()
            if symbol and symbol not in self._seen_since_connect:
                self._seen_since_connect.add(symbol)
                self._pending_first.add(symbol)
            inner(symbol, bar, closed, event_at)

        self.spike.feed.listener = _before_message
        self._connect_saved_keys()
        try:
            self.book.recover_unmanaged()
        except Exception as exc:
            self.last_error = str(exc)
        for signal_id in list(self.orders.intents):
            self.orders.finish(signal_id, "restart, not resent")

    def _connect_saved_keys(self) -> None:
        key, secret = self.keys.load()
        if not key or not secret:
            return
        try:
            self.book.connect(key, secret)
        except Exception as exc:
            self.last_error = str(exc)

    def save_keys(self, api_key: str, api_secret: str) -> dict:
        api_key = (api_key or "").strip()
        api_secret = (api_secret or "").strip()
        if len(api_key) < 8 or len(api_secret) < 8:
            raise RuntimeError("API key and secret are required")
        self.book.connect(api_key, api_secret)
        self.keys.save(api_key, api_secret)
        return {"ok": True, **self.keys.public(), "wallet": self.book.wallet}

    def clear_keys(self) -> dict:
        self.book.disconnect()
        self.keys.clear()
        return {"ok": True, **self.keys.public()}

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._loop, name="trend-bot", daemon=True)
        self.thread.start()
        self.order_thread = threading.Thread(target=self._order_loop, name="trend-bot-orders", daemon=True)
        self.order_thread.start()
        self.prepare_thread = threading.Thread(target=self._prepare_loop, name="trend-bot-prepare", daemon=True)
        self.prepare_thread.start()
        self.api._clock_live = True
        self.api.clock_offset()
        self.api.start_ticker_stream()

    def stop(self) -> None:
        """Stop new entries, then wait for the order already being sent and its stop."""
        self.running = False
        self.book.shutting_down = True
        deadline = time.time() + 15
        while self.book.order_lock.locked() and time.time() < deadline:
            time.sleep(0.05)
        if self.order_thread and self.order_thread.is_alive():
            self.order_thread.join(timeout=max(0.0, deadline - time.time()))
        try:
            self.api.close()
        except Exception:
            pass
        self.book.disconnect()
        self.spike.stop()

    def _loop(self) -> None:
        while self.running:
            try:
                self._retry_saved_keys()
                self._note_stream_health()
                self.scan()
                self._run_signal()
            except Exception as exc:
                self.last_error = str(exc)
            time.sleep(self.scan_sec)

    def _retry_saved_keys(self) -> None:
        """A failed first connect is tried again while keys are saved and there is no client."""
        if self.book.ready():
            return
        key, secret = self.keys.load()
        if not key or not secret:
            return
        self._connect_saved_keys()
        if self.book.ready():
            try:
                self.book.recover_unmanaged()
            except Exception as exc:
                self.last_error = str(exc)

    def _order_loop(self) -> None:
        while self.running:
            try:
                symbol, event, row = self.order_queue.get(timeout=0.2)
            except queue.Empty:
                continue
            try:
                self._maybe_order(symbol, event, row, time.time())
            except Exception as exc:
                self.last_error = str(exc)

    def _on_stream_connect(self) -> None:
        """A new socket starts unarmed. The first message after it only marks what is already there."""
        with self.trade_lock:
            self.trade_armed_coins.clear()
            self._message_armed.clear()
            self._seen_since_connect.clear()
            self._pending_first.clear()
        self.stream_was_down = False
        self._feed_was_connected = True
        self._seen_reconnects = int(self.spike.feed.reconnects)
        self._seen_connect_seq = int(getattr(self.spike.feed, "connect_seq", 0) or 0)
        self.trade_log.write({"status": "stream connected, coins unarmed"})

    def _note_connect_edge(self) -> None:
        connected = bool(self.spike.feed.connected)
        reconnects = int(self.spike.feed.reconnects)
        seq = int(getattr(self.spike.feed, "connect_seq", 0) or 0)
        if connected and (
            not self._feed_was_connected
            or reconnects != self._seen_reconnects
            or seq != self._seen_connect_seq
        ):
            self._on_stream_connect()
        elif not connected:
            self.stream_was_down = True
            self._feed_was_connected = False

    def _history_complete(self, symbol: str) -> bool:
        """True when the closed candles are continuous up to the running candle."""
        from trend_bot.volume_spike import BAR_SEC, DAY_MINUTES

        now = time.time()
        rows = self.spike.history.snapshot(symbol)
        while rows and int(rows[-1]["time"]) + BAR_SEC > now:
            rows.pop()
        if len(rows) < int(DAY_MINUTES):
            return False
        last = int(rows[-1]["time"])
        # Sorted unique minutes: the span shows a gap without walking every candle.
        if last - int(rows[0]["time"]) != BAR_SEC * (len(rows) - 1):
            return False
        forming, _updated = self.spike.feed.forming_bar(symbol)
        if not forming:
            return last + BAR_SEC >= int(now) - 2 * BAR_SEC
        behind = int(forming["time"]) - last
        if behind == 2 * BAR_SEC:
            # The socket is one candle ahead of the check. Keep an already armed coin armed.
            closed = self.spike.feed.snapshot(symbol)
            if closed and int(closed[-1]["time"]) == last + BAR_SEC:
                return symbol in self._message_armed
        return behind == BAR_SEC

    def _unarm(self, symbol: str) -> None:
        with self.trade_lock:
            self.trade_armed_coins.discard(symbol)
            self._message_armed.discard(symbol)

    def _after_stream_check(self, symbol: str) -> None:
        """Arm only after a complete-history evaluation. That evaluation only records."""
        symbol = str(symbol or "").upper()
        if not self._history_complete(symbol):
            self._unarm(symbol)
            return
        if symbol not in self._pending_first and symbol in self._message_armed:
            return
        # Replay before arming. Without it an old signal can look new.
        self.spike.history.replay(symbol, time.time(), self.spike.settings)
        if not self.spike.history.walk.get(symbol):
            self._unarm(symbol)
            return
        self._pending_first.discard(symbol)
        event = self.spike.consider_running(symbol)
        self._mark_existing(symbol, event)
        with self.trade_lock:
            self.trade_armed_coins.add(symbol)
            self._message_armed.add(symbol)
            self.trade_checked_at[symbol] = time.time()

    def _on_live_signal(self, symbol: str, event: dict) -> None:
        """A stream update completed the rule. Arming happens first, then a later signal may order."""
        self._note_connect_edge()
        if not self._history_complete(symbol):
            self._unarm(symbol)
            self._mark_existing(symbol, event)
            return
        with self.trade_lock:
            if symbol in self._pending_first or symbol not in self._message_armed:
                self._mark_existing(symbol, event)
                self.trade_armed_coins.add(symbol)
                self.trade_checked_at[symbol] = time.time()
                self.trade_log.write({"status": "armed", "symbol": symbol, "marked": True})
                return
            if symbol not in self.trade_armed_coins:
                self._mark_existing(symbol, event)
                self.trade_armed_coins.add(symbol)
                self.trade_checked_at[symbol] = time.time()
                self.trade_log.write({"status": "armed", "symbol": symbol, "marked": True})
                return
        with self.lock:
            row = next((item for item in self.coins if item.get("symbol") == symbol), None) or {"symbol": symbol, "price": event.get("price"), "quote_volume": 0}
        self.order_queue.put((symbol, event, row))

    def _prepare_loop(self) -> None:
        while self.running:
            try:
                self._prepare_ahead()
            except Exception as exc:
                self.last_error = str(exc)
            time.sleep(1.0)

    def _prepare_ahead(self) -> None:
        """Set isolated margin and 10x before a signal, so the order path only confirms them."""
        if not self.book.client or paused():
            return
        if int(getattr(self.api, "used_weight_1m", 0) or 0) >= 500:
            return
        with self.lock:
            symbols = [str(row.get("symbol") or "") for row in self.coins]
        prepared_now = 0
        for symbol in symbols:
            if not symbol or symbol in self.prepared or symbol in self.prepare_skip:
                continue
            try:
                self.book.client.set_isolated(symbol)
                self.book.client.set_leverage(symbol, int(self.book.leverage))
                risk = self.book.client.symbol_risk(symbol)
                margin = str(risk.get("marginType") or "").lower()
                leverage = int(float(risk.get("leverage") or 0))
                if margin == "isolated" and leverage == int(self.book.leverage):
                    self.prepared.add(symbol)
                else:
                    self.prepare_skip.add(symbol)
            except Exception as exc:
                self.prepare_skip.add(symbol)
                self.last_error = f"{symbol}: {exc}"
            prepared_now += 1
            if prepared_now >= 1:
                break

    def _run_signal(self) -> None:
        """One new volume-spike signal may call the entry point. Scan itself does not."""
        with self.lock:
            coins = list(self.coins)
        opened = {p["symbol"] for p in self.book.snapshot().get("open") or []}
        free = max(0, int(self.book.max_open) - len(opened))
        self.spike.step(coins, opened, free, self.open_from_signal)
        self._arm_ready(coins)
        self._manage_holds()

    def _manage_holds(self) -> None:
        hold = int(SETTINGS.get("max_hold_sec") or 0)
        trail = float(SETTINGS.get("trail_pct") or 0)
        if hold <= 0 and trail <= 0:
            return
        if not self.book.ready():
            return
        now = time.time()
        for pos in list(self.book.snapshot().get("open") or []):
            if hold > 0 and now - float(pos.get("opened_at") or now) >= hold:
                self.book.close_symbol(pos["symbol"], "MAX_HOLD")
                continue
            if trail > 0:
                self.book.trail_stop(pos["symbol"], trail)

    def _stale_coins(self) -> list[dict]:
        now = time.time()
        with self.lock:
            symbols = [str(row.get("symbol") or "") for row in self.coins]
        stale = []
        for symbol in symbols:
            stamp = float(self.spike.state_at.get(symbol) or 0)
            age = None if not stamp else round(now - stamp, 3)
            if age is None or age > 2:
                stale.append({"symbol": symbol, "age": age})
        stale.sort(key=lambda row: float(row["age"] or 999), reverse=True)
        return stale[:8]

    def _oldest_state_age(self) -> float | None:
        now = time.time()
        with self.lock:
            symbols = [str(row.get("symbol") or "") for row in self.coins]
        ages = []
        for symbol in symbols:
            stamp = float(self.spike.state_at.get(symbol) or 0)
            if stamp:
                ages.append(now - stamp)
        if not ages:
            return None
        return round(max(ages), 3)

    def _note_stream_health(self) -> None:
        """A disconnect unarms every coin. The next message only marks, it does not trade."""
        self._note_connect_edge()
        healthy = self.spike.stream_healthy()
        if not healthy:
            self.stream_was_down = True
            self._feed_was_connected = bool(self.spike.feed.connected)
            return
        if self.stream_was_down:
            self._on_stream_connect()
            self.trade_log.write({"status": "stream recovered, coins rearmed"})

    def save_trade_settings(self, body: dict) -> dict:
        """Save live, side, and dollar settings. They apply to the next new trade only."""
        if not isinstance(body, dict):
            raise ValueError("settings missing")
        for name in ("live", "buy", "sell"):
            if not isinstance(body.get(name), bool):
                raise ValueError(f"{name} must be on or off")
        try:
            stop = float(body.get("stop_usd"))
            take = float(body.get("take_usd"))
        except (TypeError, ValueError):
            raise ValueError("stop and target must be dollar amounts")
        if not (0 < stop <= 5 and 0 < take <= 20 and take > stop):
            raise ValueError("stop must be above 0 and below the target, and both must stay within the dollar limits")
        # $3 margin at 10x is about $30. Liquidation is near a $3 loss, so the stop must stay below that.
        if stop >= 2.5:
            raise ValueError("stop must stay below the liquidation loss at $3 margin and 10x")
        was_sell = side_trade_on(self.sides_path, "SHORT")
        if body["sell"] and not was_sell:
            self._remember_sell_signals()
        self._write_json(self.switch_path, {"enabled": body["live"]})
        self._write_json(self.sides_path, {"buy": body["buy"], "sell": body["sell"]})
        self._write_json(self.exits_path, {"stop_usd": stop, "take_usd": take})
        return {
            "live": trade_switch_on(self.switch_path),
            "buy": side_trade_on(self.sides_path, "LONG"),
            "sell": side_trade_on(self.sides_path, "SHORT"),
            "stop_usd": exit_dollars(self.exits_path)[0],
            "take_usd": exit_dollars(self.exits_path)[1],
        }

    def _write_json(self, path: Path, payload: dict) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload) + "\n", encoding="utf-8")
        tmp.replace(path)

    def _remember_sell_signals(self) -> None:
        """A SELL that arrived while SELL trades were off must not open when SELL turns on."""
        now = time.time()
        symbols = set(self.spike.history.walk) | set(self.spike.live_events)
        for symbol in symbols:
            walked = self.spike.history.walk.get(symbol) or {}
            events = list(walked.get("events") or []) + list(self.spike.live_events.get(symbol) or [])
            for event in events:
                if str(event.get("side") or "") != "SHORT":
                    continue
                start = int(event.get("start_time") or 0)
                if start and now - float(event.get("trigger_time") or start) < 24 * 3600:
                    self.orders.remember(self.spike.state.signal_id(symbol, start, "SHORT"))

    def trade_enabled(self) -> bool:
        return (not DISPLAY_ONLY) and bool(SETTINGS.get("enabled")) and trade_switch_on(self.switch_path)

    def _coin_history_ready(self, symbol: str, now: float) -> bool:
        from trend_bot.volume_spike import DAY_MINUTES, closed_bars

        closed = closed_bars(self.spike.history.snapshot(symbol), now)
        forming, _updated = self.spike.feed.forming_bar(symbol)
        if not forming or len(closed) < int(DAY_MINUTES):
            return False
        return int(closed[-1]["time"]) == int(forming["time"]) - 60

    def _mark_existing(self, symbol: str, event: dict | None) -> None:
        if event:
            self.orders.remember(self.spike.state.signal_id(symbol, int(event.get("start_time") or 0), str(event.get("side") or "")))
        replay = self.spike.history.replay(symbol, time.time(), self.spike.settings)
        current = replay.get("current") if replay.get("ready") else None
        if current and current.get("side"):
            self.orders.remember(self.spike.state.signal_id(symbol, int(current.get("start_time") or 0), str(current.get("side") or "")))

    def _arm_ready(self, coins: list[dict]) -> None:
        """Mark signals that already exist. Orders come only from a later stream update."""
        now = time.time()
        for row in coins:
            symbol = str(row.get("symbol") or "")
            if not symbol:
                continue
            if not self._history_complete(symbol):
                self._unarm(symbol)
                self._history_was_short.add(symbol)
                continue
            if symbol in self._history_was_short:
                # The gap is filled. Replay the full history before this coin can trade again.
                self.spike.history.walk.pop(symbol, None)
                self.spike.history.replay_cache.pop(symbol, None)
                replay = self.spike.history.replay(symbol, time.time(), self.spike.settings)
                self.spike.note_closed_signal(symbol, replay.get("current"))
                self._history_was_short.discard(symbol)
                self._unarm(symbol)
            if symbol in self.trade_armed_coins:
                continue
            if not self.spike.history.walk.get(symbol):
                continue
            event = self.spike.consider_running(symbol, now)
            with self.trade_lock:
                if symbol in self.trade_armed_coins:
                    continue
                self._mark_existing(symbol, event)
                self.trade_armed_coins.add(symbol)
                self.trade_checked_at[symbol] = now
            self.trade_log.write({"status": "armed", "symbol": symbol, "marked": bool(event)})

    def _trade_running(self, coins: list[dict]) -> None:
        """Order only a signal that fired on the running candle after this coin was armed."""
        from trend_bot.signal_trade import TRADE_WINDOW_SEC

        now = time.time()
        for row in coins:
            symbol = str(row.get("symbol") or "")
            if not symbol:
                continue
            if not self._coin_history_ready(symbol, now):
                continue
            event = self.spike.consider_running(symbol, now)
            if symbol not in self.trade_armed_coins or symbol not in self._message_armed:
                self._mark_existing(symbol, event)
                self.trade_armed_coins.add(symbol)
                self.trade_checked_at[symbol] = now
                self.trade_log.write({"status": "armed", "symbol": symbol, "marked": bool(event)})
                continue
            self.trade_checked_at[symbol] = now
            if not event:
                continue
            # The 5-second limit counts from the event, not from when this check ran.
            event_at = float(event.get("trigger_time") or 0)
            if event_at <= 0 or now - event_at > TRADE_WINDOW_SEC:
                signal_id = self.spike.state.signal_id(symbol, int(event.get("start_time") or 0), str(event.get("side") or ""))
                self.orders.remember(signal_id)
                self.trade_log.write({"signal_id": signal_id, "symbol": symbol, "status": "skipped", "reason": "signal missed, older than a few seconds"})
                continue
            self._maybe_order(symbol, event, row, now)

    def _maybe_order(self, symbol: str, event: dict, row: dict, now: float) -> None:
        from trend_bot.signal_trade import TRADE_WINDOW_SEC

        side = str(event.get("side") or "")
        signal_id = self.spike.state.signal_id(symbol, int(event.get("start_time") or 0), side)
        forming, stream_at = self.spike.feed.forming_bar(symbol)
        price = float((forming or {}).get("close") or row.get("price") or 0)
        bid = ask = 0.0
        try:
            bid, ask = self.api.book_ticker(symbol)
        except Exception as exc:
            self.last_error = str(exc)
        opened = self.book.snapshot().get("open") or []
        held = next((pos for pos in opened if pos.get("symbol") == symbol), None)
        with self.lock:
            listed = any(str(item.get("symbol") or "") == symbol for item in self.coins)
        if not listed and not held:
            self.orders.remember(signal_id)
            self.trade_log.write({"signal_id": signal_id, "symbol": symbol, "side": side, "status": "skipped", "reason": "coin left the list", "price": event.get("price")})
            return
        slots = max(0, int(self.book.max_open) - len(opened))
        if held and held.get("side") != side:
            slots += 1
        filters = None
        try:
            filters = self.book.client.known_filters(symbol) if self.book.client else None
        except Exception:
            filters = None
        min_reason = ""
        if not filters:
            min_reason = "exchange filters unavailable"
        else:
            from trend_bot.orders import minimum_order_reason

            min_reason = minimum_order_reason(price, float(filters["step"]), float(filters["min_qty"]), float(filters["min_notional"]))
        reason = skip_reason(
            switch_on=self.trade_enabled(),
            started_at=float(self.spike.started_at),
            trigger_time=float(event.get("trigger_time") or 0),
            now=now,
            signal_price=float(event.get("price") or 0),
            last_price=price,
            bid=bid,
            ask=ask,
            stream_age=now - float(stream_at or 0),
            paused=paused(),
            slots=slots,
            min_reason=min_reason,
        )
        if not self.spike.stream_healthy():
            reason = reason or "stream disconnected"
        if not side_trade_on(self.sides_path, side):
            reason = reason or ("SELL trades off" if side == "SHORT" else "BUY trades off")
        if reason:
            self.orders.remember(signal_id)
            self.trade_log.write({"signal_id": signal_id, "symbol": symbol, "side": side, "status": "skipped", "reason": reason, "price": event.get("price")})
            return
        if not self.orders.claim(signal_id):
            self.trade_log.write({"signal_id": signal_id, "status": "duplicate"})
            return
        if held and held.get("side") != side:
            closed = self.book.close_symbol(symbol, "OPPOSITE")
            self.book.sync()
            still = [pos for pos in self.book.client.positions() if pos.get("symbol") == symbol] if self.book.client else []
            if still:
                self.orders.finish(signal_id, "flip close not confirmed")
                self.trade_log.write({"signal_id": signal_id, "status": "flip close not confirmed"})
                return
            self.trade_log.write({"signal_id": signal_id, "status": "closed opposite", "closed": bool(closed)})
        elif held:
            self.orders.finish(signal_id, "already open")
            return
        # The account sync can take longer than the 5-second window. Check again just before the send.
        late = time.time() - float(event.get("trigger_time") or 0) > TRADE_WINDOW_SEC
        if late or not self.trade_enabled() or not side_trade_on(self.sides_path, side):
            why = "signal missed, older than a few seconds" if late else (
                "master switch off" if not self.trade_enabled() else ("SELL trades off" if side == "SHORT" else "BUY trades off")
            )
            self.orders.finish(signal_id, why)
            self.trade_log.write({"signal_id": signal_id, "symbol": symbol, "side": side, "status": "skipped", "reason": why})
            return
        self.book.entry_trigger = float(event.get("trigger_time") or 0)
        try:
            trade = self.open_from_signal(symbol, side, float(event.get("price") or 0), 0.0, 0.0, event)
        finally:
            self.book.entry_trigger = 0.0
        if not trade:
            self.orders.finish(signal_id, self.book.last_error or "order failed")
            return
        self.orders.finish(signal_id, "opened")
        self.trade_log.write({
            "signal_id": signal_id,
            "symbol": symbol,
            "side": side,
            "status": "opened",
            "signal_price": event.get("price"),
            "trigger_time": event.get("trigger_time"),
            "fill": trade.get("entry"),
            "stop": trade.get("stop"),
            "take": trade.get("take"),
            "qty": trade.get("qty"),
        })

    def open_from_signal(self, coin: str, side: str, entry: float, stop: float, take: float, event: dict | None = None) -> dict | None:
        """One entry point. The volume-spike runner calls this once per new signal."""
        from trend_bot.signal_trade import TRADE_WINDOW_SEC

        volume = 0.0
        symbol = str(coin or "").upper()
        if self.switch_path.exists() and not self.trade_enabled():
            self.last_error = f"{symbol}: master switch off"
            return None
        if not side_trade_on(self.sides_path, side):
            self.last_error = f"{symbol}: {'SELL' if side == 'SHORT' else 'BUY'} trades off"
            return None
        if event and time.time() - float(event.get("trigger_time") or 0) > TRADE_WINDOW_SEC:
            self.last_error = f"{symbol}: signal missed, older than a few seconds"
            return None
        with self.lock:
            row = next((item for item in self.coins if item.get("symbol") == symbol), None)
        if row:
            volume = float(row.get("quote_volume") or 0)
        if volume <= 0:
            try:
                volume = float(self.api.ticker_row(symbol).get("quote_volume") or 0)
            except Exception as exc:
                self.last_error = str(exc)
                return None
        return self.book.open_signal(symbol, side, entry, stop, take, volume)

    def _with_open_pairs(self, uni: list[dict]) -> list[dict]:
        seen = {row["symbol"] for row in uni}
        extra = []
        for pos in self.book.snapshot().get("open") or []:
            sym = str(pos.get("symbol") or "")
            if not sym or sym in seen:
                continue
            try:
                extra.append(self.api.ticker_row(sym))
            except Exception as exc:
                self.last_error = f"{sym}: {exc}"
                extra.append({"symbol": sym, "price": 0, "change_pct": 0, "quote_volume": 0, "bucket": "OPEN"})
            seen.add(sym)
        return uni + extra

    def scan(self) -> None:
        if not self.scan_lock.acquire(blocking=False):
            return
        try:
            self._scan()
        finally:
            self.scan_lock.release()

    def _scan(self) -> None:
        if paused():
            self.last_error = pause_message()
            pending = bool((self.book.state.get("pending_entries") or {}))
            if self.book.ready() and (self.book.state.get("open") or pending):
                try:
                    self._sync_book(force=False)
                except Exception as exc:
                    self.last_error = str(exc)
            return
        if self.book.ready():
            try:
                self._sync_book(force=True)
            except Exception as exc:
                self.last_error = str(exc)
        uni = self._with_open_pairs(self.api.top_movers(MOVERS_PER_SIDE, min_quote_volume=MIN_QUOTE))
        coins = []
        for row in uni:
            symbol = str(row.get("symbol") or "")
            reading = self.spike.reading(symbol)
            coins.append({
                "symbol": symbol,
                "price": float(row.get("price") or 0),
                "change_pct": row.get("change_pct"),
                "quote_volume": float(row.get("quote_volume") or 0),
                "bucket": str(row.get("bucket") or ""),
                "volume_multiple": reading.get("volume_multiple"),
                "window_move": reading.get("move"),
                "signal": reading.get("signal") or "",
            })
        self.api_ok = True
        if not self.last_error.startswith("Exchange position"):
            self.last_error = ""
        with self.lock:
            self.coins = coins
            self.last_scan_at = int(time.time())
            open_syms = {p["symbol"] for p in self.book.snapshot().get("open") or []}
            names = {row["symbol"] for row in coins}
            if coins and self.selected not in names and self.selected not in open_syms:
                self.selected = coins[0]["symbol"]

    def _sync_book(self, force: bool = False) -> None:
        if not self.book.ready():
            return
        now = time.time()
        gap = 30.0 if paused() else 1.0
        if not force and now - self._sync_at < gap:
            return
        if paused() and now - self._sync_at < 30.0 and not (self.book.state.get("pending_entries") or {}):
            return
        self.book.sync()
        self._sync_at = now

    def refresh_marks(self) -> None:
        if not self.book.ready():
            return
        now = time.time()
        if now - self._marks_at < 0.8:
            return
        if paused() and time.time() - self._sync_at < 30.0:
            return
        if not self.book.sync_marks():
            self._sync_book(force=not paused())
        self._marks_at = time.time()

    def _price_tick(self, symbol: str) -> str:
        try:
            known = self.book.client.known_filters(symbol)
        except Exception:
            known = None
        if not known:
            return ""
        return str(known.get("tick") or "")

    def _priced_reading(self, symbol: str, reading: dict) -> dict:
        if not reading or not reading.get("signal"):
            return reading
        priced = dict(reading)
        priced["note"] = _analysis(
            priced.get("signal") or "",
            int(priced.get("start_time") or 0),
            float(priced.get("start_price") or 0),
            priced.get("change"),
            priced.get("volume_multiple"),
            priced.get("day_change"),
            self._price_tick(symbol),
        )
        return priced

    def _signal_marks(self, symbol: str, chart_bars: list[dict], interval: str) -> list[dict]:
        from trend_bot.volume_spike import INTERVAL_SEC, _mark

        span = INTERVAL_SEC.get(interval) or 60
        marks = []
        for event in self.spike.events.get(symbol) or []:
            marks.append(_mark(chart_bars, span, int(event.get("start_time") or 0), event.get("side") or "", "start"))
            if event.get("status") == "ended" and event.get("end_time"):
                marks.append(_mark(chart_bars, span, int(event["end_time"]), event.get("side") or "", "end"))
        return [mark for mark in marks if mark]

    def _chart_reading(self, symbol: str, replay: dict | None = None) -> dict:
        from trend_bot.volume_spike import closed_bars, reading_from_replay

        if replay and replay.get("ready"):
            bars = self.spike.feed.snapshot(symbol)
            closed = closed_bars(bars, time.time())
            late = (not closed) or time.time() >= int(closed[-1]["time"]) + 120
            price = 0.0
            with self.lock:
                row = next((item for item in self.coins if item.get("symbol") == symbol), None)
            if row:
                price = float(row.get("price") or 0)
            reading = reading_from_replay(replay, price, late)
        else:
            reading = self.spike.reading(symbol)
        return self._priced_reading(symbol, reading)

    def _chart_signal(self, symbol: str, replay: dict | None = None) -> str:
        reading = self._chart_reading(symbol, replay)
        if reading.get("reason") == "waiting" or not reading.get("ready"):
            return ""
        return str(reading.get("signal") or "")

    def _chart_analysis(self, symbol: str, replay: dict | None = None) -> str:
        parts = []
        reading = self._chart_reading(symbol, replay)
        if reading.get("reason") == "waiting":
            parts.append("waiting for data")
        elif reading.get("note"):
            parts.append(str(reading.get("note")))
        elif not reading.get("ready"):
            parts.append("waiting for data")
        return " · ".join(parts)

    def chart(self, symbol: str, interval: str = "4h") -> dict:
        allowed = {"1m", "5m", "15m", "1h", "2h", "4h"}
        interval = interval if interval in allowed else "4h"
        try:
            return self._chart_live(symbol, interval)
        except Exception as exc:
            self.last_error = f"{symbol}: {exc}"
            cached = self._chart_cache.get((symbol, interval))
            if cached:
                return {**cached, "stale": True}
            raise

    def _chart_live(self, symbol: str, interval: str) -> dict:
        # Cache until the candle closes. klines() already drops a closed cached bar.
        # The 1m chart uses the selected coin's cached 48h history when that history is ready.
        replay = self.spike.chart_history(symbol)
        hist = self.spike.history.snapshot(symbol) if interval == "1m" else []
        if interval == "1m" and len(hist) >= chart_limit("1m"):
            bars = hist[-chart_limit("1m") :]
        else:
            bars = self.api.klines(symbol, interval, chart_limit(interval), max_age=120)
        live_px = 0.0
        with self.lock:
            row = next((item for item in self.coins if item.get("symbol") == symbol), None)
        if row:
            live_px = float(row.get("price") or 0)
        if not live_px:
            try:
                live_px = float(self.api.last_price(symbol) or 0)
            except Exception:
                live_px = 0.0
        pos = next((p for p in self.book.snapshot()["open"] if p["symbol"] == symbol), None)
        marks = history_marks(replay, bars, interval) if replay.get("ready") else []
        payload = {
            "symbol": symbol,
            "interval": interval,
            "bars": bars,
            "position": pos,
            "price": live_px or (float(bars[-1]["close"]) if bars else 0.0),
            "live": True,
            "marks": marks,
            "signals": replay.get("signals") or [],
            "history_ready": bool(replay.get("ready")),
            "analysis": self._chart_analysis(symbol, replay),
            "price_tick": self._price_tick(symbol),
            "signal": self._chart_signal(symbol, replay),
        }
        self._chart_cache[(symbol, interval)] = payload
        return payload

    def state(self) -> dict:
        if paused():
            self.last_error = pause_message()
        # The page reuses the last account read from the scan. It does not fetch the account again.
        if self.book.ready() and paused() and (self.book.state.get("open") or self.book.state.get("pending_entries")):
            try:
                self._sync_book()
            except Exception as exc:
                self.last_error = str(exc)
        snap = self.book.snapshot()
        with self.lock:
            coins = list(self.coins)
            selected = self.selected
            last_scan = self.last_scan_at
            err = self.last_error or self.book.last_error
        for row in coins:
            symbol = str(row.get("symbol") or "")
            reading = self._priced_reading(symbol, self.spike.reading(symbol))
            row["volume_multiple"] = reading.get("volume_multiple")
            row["window_move"] = reading.get("move")
            row["signal"] = reading.get("signal") or ""
            row["spike"] = reading
        coins.sort(key=lambda row: (
            0 if row.get("signal") else 1,
            -float(row.get("quote_volume") or 0),
        ))
        keys = self.keys.public()
        return {
            "ok": True,
            "product": "Trend Bot",
            "mode": "LIVE",
            "live_orders": bool(keys["configured"] and self.book.ready()),
            "keys": keys,
            "universe": f"Futures top {MOVERS_PER_SIDE} gainers + top {MOVERS_PER_SIDE} losers, 10M+ volume, plus open trades",
            "movers_per_side": MOVERS_PER_SIDE,
            "min_quote_volume": MIN_QUOTE,
            "chart_refresh_sec": 1,
            "scan_sec": self.scan_sec,
            "margin_usdt": self.book.margin_usdt,
            "leverage": self.book.leverage,
            "max_open": self.book.max_open,
            "selected": selected,
            "last_scan_at": last_scan,
            "scan_age_sec": int(time.time() - last_scan) if last_scan else None,
            "api_ok": self.api_ok,
            "error": pause_message() or err,
            "binance_pause": pause_message(),
            "coins": coins,
            "signal_enabled": self.trade_enabled(),
            "signal_display_only": not self.trade_enabled(),
            "trade_switch": trade_switch_on(self.switch_path),
            "buy_trades": side_trade_on(self.sides_path, "LONG"),
            "sell_trades": side_trade_on(self.sides_path, "SHORT"),
            "stop_usd": exit_dollars(self.exits_path)[0],
            "take_usd": exit_dollars(self.exits_path)[1],
            "daily_loss_limit": bool(self.book.daily_loss_limit),
            "prepared_coins": len(self.prepared),
            "armed_coins": len(self.trade_armed_coins),
            "oldest_state_age_sec": self._oldest_state_age(),
            "stale_coins": self._stale_coins(),
            "stream_listener_calls": int(self.spike.feed.listener_calls),
            "stream_listener_errors": int(self.spike.feed.listener_errors),
            "stream_listener_error": self.spike.feed.listener_error,
            "stream_healthy": self.spike.stream_healthy(),
            "stream_reconnects": int(self.spike.feed.reconnects),
            "check_delay": self.spike.delay_report(),
            "signal_window_minutes": int(SETTINGS.get("window_minutes") or 15),
            "signal_weight": expected_weight(len(coins) or 100),
            "signal_seeded": self.spike.seeded_count(),
            "signal_seed_done": self.spike.seed_done([str(row.get("symbol") or "") for row in coins]),
            "signal_stream_updates": int(self.spike.feed.stream_updates),
            "signal_fallback_updates": int(self.spike.feed.fallback_updates),
            "signal_close_seen": self.spike.feed.close_report(),
            "used_weight_1m": int(getattr(self.api, "used_weight_1m", 0) or 0),
            **snap,
        }
