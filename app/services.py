"""Cross-cutting service helpers: build API clients and manage the Google access token."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy.orm import Session

from app import crypto
from app.config import get_settings
from app.integrations.google import GoogleAuthError, GooglePhotosClient, refresh_access_token
from app.integrations.immich import ImmichClient
from app.models import GoogleAuth, ImmichConnection, utcnow
from app.schemas import ConnectionStatus


class NotConfigured(RuntimeError):
    pass


def build_connection_status(session: Session) -> ConnectionStatus:
    conn = session.get(ImmichConnection, 1)
    auth = session.get(GoogleAuth, 1)
    return ConnectionStatus(
        immich_status=conn.status if conn else "unconfigured",
        immich_base_url=conn.base_url if conn else None,
        immich_last_error=conn.last_error if conn else None,
        google_connected=bool(auth and auth.refresh_token_enc),
        google_email=auth.google_email if auth else None,
        google_reauth_needed=bool(auth and auth.refresh_failed_at is not None),
        google_configured=get_settings().google_configured,
    )


def get_immich_client(session: Session) -> ImmichClient:
    conn = session.get(ImmichConnection, 1)
    if not conn or not conn.base_url or not conn.api_key_enc:
        raise NotConfigured("Connexion Immich non configurée")
    api_key = crypto.try_decrypt(conn.api_key_enc)
    if not api_key:
        raise NotConfigured("Clé API Immich illisible (APP_SECRET modifié ?)")
    return ImmichClient(conn.base_url, api_key)


def get_google_access_token(session: Session) -> str:
    """Return a valid access token, refreshing (and persisting) if needed.

    Raises GoogleAuthError if the refresh token is invalid/expired (re-consent required); the
    caller/handler surfaces this as the 're-auth needed' banner via refresh_failed_at.
    """
    auth = session.get(GoogleAuth, 1)
    if not auth or not auth.refresh_token_enc:
        raise NotConfigured("Compte Google non connecté")

    # Reuse cached access token if it is still comfortably valid. Datetimes stored in SQLite are
    # naive UTC, so compare against a naive-UTC "now".
    now_naive = datetime.now(UTC).replace(tzinfo=None)
    if auth.access_token_enc and auth.access_token_expiry:
        if auth.access_token_expiry > now_naive + timedelta(seconds=60):
            token = crypto.try_decrypt(auth.access_token_enc)
            if token:
                return token

    refresh_token = crypto.try_decrypt(auth.refresh_token_enc)
    if not refresh_token:
        raise NotConfigured("Refresh token Google illisible (APP_SECRET modifié ?)")

    try:
        access_token, expiry = refresh_access_token(refresh_token)
    except GoogleAuthError:
        auth.refresh_failed_at = utcnow()
        session.flush()
        raise

    auth.access_token_enc = crypto.encrypt(access_token)
    auth.access_token_expiry = expiry.replace(tzinfo=None) if expiry else None
    auth.last_refresh_at = utcnow()
    auth.refresh_failed_at = None
    session.flush()
    return access_token


def get_google_client(session: Session) -> GooglePhotosClient:
    return GooglePhotosClient(get_google_access_token(session))
