from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app import crypto
from app.db import session_scope
from app.models import GoogleAuth


def test_access_token_cache_uses_naive_comparison(monkeypatch):
    import app.services as services

    calls = {"n": 0}

    def fake_refresh(_refresh_token):
        calls["n"] += 1
        return "access-tok", datetime.now(UTC) + timedelta(hours=1)

    monkeypatch.setattr(services, "refresh_access_token", fake_refresh)

    with session_scope() as s:
        s.get(GoogleAuth, 1).refresh_token_enc = crypto.encrypt("refresh-tok")

    # First call refreshes and caches.
    with session_scope() as s:
        assert services.get_google_access_token(s) == "access-tok"
    assert calls["n"] == 1

    # Second call must reuse the cached token (no crash on naive/aware compare, no refresh).
    with session_scope() as s:
        assert services.get_google_access_token(s) == "access-tok"
    assert calls["n"] == 1


def test_expired_access_token_triggers_refresh(monkeypatch):
    import app.services as services

    calls = {"n": 0}

    def fake_refresh(_refresh_token):
        calls["n"] += 1
        return f"tok-{calls['n']}", datetime.now(UTC) + timedelta(hours=1)

    monkeypatch.setattr(services, "refresh_access_token", fake_refresh)

    with session_scope() as s:
        auth = s.get(GoogleAuth, 1)
        auth.refresh_token_enc = crypto.encrypt("refresh-tok")
        auth.access_token_enc = crypto.encrypt("old")
        # Already expired (naive UTC in the past).
        auth.access_token_expiry = datetime.now(UTC).replace(tzinfo=None) - timedelta(minutes=5)

    with session_scope() as s:
        assert services.get_google_access_token(s) == "tok-1"
    assert calls["n"] == 1
