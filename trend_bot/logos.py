"""Fetch and cache coin logos for the dashboard."""

from __future__ import annotations

import re
from pathlib import Path

import httpx

SAFE = re.compile(r"^[A-Z0-9]{1,24}$")
BINANCE_LOGO = "https://bin.bnbstatic.com/static/assets/logos/{asset}.png"
COINGECKO = "https://api.coingecko.com/api/v3/coins/markets"


def base_asset(symbol: str) -> str:
    asset = (symbol or "").upper().strip()
    if asset.endswith("USDT"):
        asset = asset[:-4]
    return asset


def _candidates(asset: str) -> list[str]:
    out = [asset]
    lead = asset.lstrip("0123456789")
    if lead and lead not in out:
        out.append(lead)
    trail = asset.rstrip("0123456789")
    if trail and trail not in out:
        out.append(trail)
    return out


def _svg_fallback(asset: str) -> bytes:
    letters = asset[:4] or "?"
    hue = sum(ord(ch) for ch in asset) % 360
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64">'
        f'<circle cx="32" cy="32" r="32" fill="hsl({hue} 55% 38%)"/>'
        f'<text x="32" y="38" text-anchor="middle" font-family="Arial,sans-serif" '
        f'font-size="16" font-weight="700" fill="#fff">{letters}</text></svg>'
    )
    return svg.encode("utf-8")


class LogoStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self._client = httpx.Client(timeout=10.0, headers={"User-Agent": "trend-bot/1.0"}, follow_redirects=True)

    def get(self, symbol: str) -> tuple[bytes, str]:
        asset = base_asset(symbol)
        if not SAFE.match(asset):
            return _svg_fallback("?"), "image/svg+xml"
        for name, mime in ((f"{asset}.png", "image/png"), (f"{asset}.jpg", "image/jpeg"), (f"{asset}.webp", "image/webp")):
            path = self.directory / name
            if path.exists() and path.stat().st_size > 40:
                return path.read_bytes(), mime
        data, mime, ext = self._download(asset)
        if data:
            (self.directory / f"{asset}.{ext}").write_bytes(data)
            return data, mime
        return _svg_fallback(asset), "image/svg+xml"

    def _download(self, asset: str) -> tuple[bytes | None, str, str]:
        for cand in _candidates(asset):
            got = self._get_image(BINANCE_LOGO.format(asset=cand))
            if got:
                return got
        for cand in _candidates(asset):
            try:
                r = self._client.get(COINGECKO, params={"vs_currency": "usd", "symbols": cand.lower(), "per_page": 5})
                if r.status_code != 200:
                    continue
                rows = r.json()
                if not isinstance(rows, list) or not rows:
                    continue
                exact = [row for row in rows if str(row.get("symbol") or "").lower() == cand.lower()]
                pick = (exact or rows)[0]
                if pick.get("image"):
                    got = self._get_image(str(pick["image"]))
                    if got:
                        return got
            except Exception:
                continue
        return None, "", ""

    def _get_image(self, url: str) -> tuple[bytes, str, str] | None:
        try:
            r = self._client.get(url)
        except Exception:
            return None
        if r.status_code != 200 or len(r.content) < 40:
            return None
        ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype == "image/png" or r.content.startswith(b"\x89PNG"):
            return r.content, "image/png", "png"
        if ctype in {"image/jpeg", "image/jpg"} or r.content[:2] == b"\xff\xd8":
            return r.content, "image/jpeg", "jpg"
        if ctype == "image/webp" or r.content[:4] == b"RIFF":
            return r.content, "image/webp", "webp"
        return None
