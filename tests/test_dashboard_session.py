"""Durable signed dashboard sessions survive process restart."""

from __future__ import annotations

import os

from futures_ai_bot.dashboard.auth import SessionStore


def test_signed_session_valid_across_new_store(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "unit-test-pass-xyz")
    a = SessionStore(ttl_sec=3600)
    token = a.create()
    assert a.valid(token) is True
    # Simulate dashboard restart: brand-new in-memory store, same secret
    b = SessionStore(ttl_sec=3600)
    assert b.valid(token) is True


def test_revoked_token_rejected(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "unit-test-pass-xyz")
    store = SessionStore(ttl_sec=3600)
    token = store.create()
    store.revoke(token)
    assert store.valid(token) is False


def test_tampered_token_rejected(monkeypatch) -> None:
    monkeypatch.setenv("ADMIN_PASSWORD", "unit-test-pass-xyz")
    store = SessionStore(ttl_sec=3600)
    token = store.create()
    bad = token[:-4] + ("abcd" if not token.endswith("abcd") else "efgh")
    assert store.valid(bad) is False
