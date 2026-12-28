"""Answer a coin logo at once. A missing one is downloaded behind the page, one at a time."""

from __future__ import annotations

import queue
import threading
import time

from trend_bot.logos import LogoStore, _svg_fallback, base_asset

RETRY_SEC = 6 * 3600
SUFFIXES = (("png", "image/png"), ("jpg", "image/jpeg"), ("webp", "image/webp"))


class LogoFeed:
    def __init__(self, store: LogoStore) -> None:
        self.store = store
        self.lock = threading.Lock()
        self.tried: dict[str, float] = {}
        self.wanted: queue.Queue = queue.Queue()
        self.thread: threading.Thread | None = None

    def get(self, symbol: str) -> tuple[bytes, str, int]:
        """Image, type, and how long the browser may keep it."""
        asset = base_asset(symbol)
        for suffix, mime in SUFFIXES:
            path = self.store.directory / f"{asset}.{suffix}"
            if asset.isalnum() and path.exists() and path.stat().st_size > 40:
                return path.read_bytes(), mime, 7 * 86400
        self._ask(asset)
        return _svg_fallback(asset if asset.isalnum() else "?"), "image/svg+xml", 300

    def _ask(self, asset: str) -> None:
        now = time.time()
        with self.lock:
            if not asset.isalnum() or now - self.tried.get(asset, 0) < RETRY_SEC or len(self.tried) > 2000:
                return
            self.tried[asset] = now
            self.wanted.put(asset)
            if not self.thread or not self.thread.is_alive():
                self.thread = threading.Thread(target=self._loop, name="trend-bot-logos", daemon=True)
                self.thread.start()

    def _loop(self) -> None:
        while True:
            asset = self.wanted.get()
            try:
                self.store.get(asset)
            except Exception:
                pass
