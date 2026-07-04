"""Immich connection endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app import crypto
from app.db import get_db
from app.integrations.immich import ImmichClient
from app.models import ImmichConnection, utcnow
from app.schemas import ConnectionStatus, ImmichIn
from app.services import build_connection_status

router = APIRouter(tags=["immich"])


@router.put("/immich", response_model=ConnectionStatus)
async def set_immich(payload: ImmichIn, db: Session = Depends(get_db)) -> ConnectionStatus:
    conn = db.get(ImmichConnection, 1)
    conn.base_url = payload.base_url.strip()
    conn.api_key_enc = crypto.encrypt(payload.api_key.strip())
    conn.last_tested_at = utcnow()
    try:
        client = ImmichClient(conn.base_url, payload.api_key.strip())
        await client.test()
        conn.status = "ok"
        conn.last_error = None
    except Exception as e:  # noqa: BLE001
        conn.status = "error"
        conn.last_error = str(e)
    db.flush()
    return build_connection_status(db)
