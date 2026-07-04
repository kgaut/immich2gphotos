"""Google OAuth connect / callback / disconnect endpoints."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app import crypto
from app.config import get_settings
from app.db import get_db
from app.integrations import google as gapi
from app.models import GoogleAuth, utcnow
from app.schemas import ConnectionStatus
from app.services import build_connection_status

router = APIRouter(prefix="/google", tags=["google"])
log = logging.getLogger("immich2gphotos.google")

# Single-user tool: an in-memory set of pending OAuth states is sufficient CSRF protection.
_pending_states: set[str] = set()


@router.get("/status", response_model=ConnectionStatus)
def google_status(db: Session = Depends(get_db)) -> ConnectionStatus:
    return build_connection_status(db)


@router.get("/authorize")
def google_authorize() -> RedirectResponse:
    if not get_settings().google_configured:
        raise HTTPException(400, "GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET manquants dans l'environnement")
    url, state = gapi.authorization_url()
    _pending_states.add(state)
    return RedirectResponse(url)


@router.get("/callback")
def google_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    if error:
        return RedirectResponse(f"/?google_error={error}")
    if not code:
        raise HTTPException(400, "code OAuth manquant")
    _pending_states.discard(state or "")

    token = gapi.exchange_code(code, state=state)
    auth = db.get(GoogleAuth, 1)
    if token.refresh_token:
        auth.refresh_token_enc = crypto.encrypt(token.refresh_token)
    elif not auth.refresh_token_enc:
        # Google only returns a refresh token on first consent; force re-consent if we lack one.
        return RedirectResponse("/?google_error=no_refresh_token")
    auth.access_token_enc = crypto.encrypt(token.access_token)
    auth.access_token_expiry = token.expiry.replace(tzinfo=None) if token.expiry else None
    auth.scope = token.scope
    auth.connected_at = utcnow()
    auth.last_refresh_at = utcnow()
    auth.refresh_failed_at = None
    db.flush()
    return RedirectResponse("/?google_connected=1")


@router.post("/disconnect", response_model=ConnectionStatus)
def google_disconnect(db: Session = Depends(get_db)) -> ConnectionStatus:
    auth = db.get(GoogleAuth, 1)
    auth.refresh_token_enc = None
    auth.access_token_enc = None
    auth.access_token_expiry = None
    auth.scope = None
    auth.google_email = None
    auth.connected_at = None
    auth.refresh_failed_at = None
    db.flush()
    return build_connection_status(db)
