"""Album listing + per-album sync toggle, plus manual sync trigger."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.queue import enqueue
from app.db import get_db
from app.models import AlbumSync, JobType
from app.schemas import AlbumOut, AlbumToggleIn, GoogleAlbumOut
from app.services import NotConfigured, get_google_client

router = APIRouter(tags=["albums"])


@router.get("/immich-albums", response_model=list[AlbumOut])
def list_immich_albums(db: Session = Depends(get_db)) -> list[AlbumOut]:
    rows = db.scalars(select(AlbumSync).order_by(AlbumSync.immich_album_name)).all()
    return [
        AlbumOut(
            immich_album_id=r.immich_album_id,
            immich_album_name=r.immich_album_name,
            asset_count=r.asset_count,
            enabled=r.enabled,
            google_album_id=r.google_album_id,
            last_membership_sync=r.last_membership_sync,
        )
        for r in rows
    ]


@router.put("/immich-albums/{album_id}", response_model=AlbumOut)
def toggle_album(album_id: str, payload: AlbumToggleIn, db: Session = Depends(get_db)) -> AlbumOut:
    row = db.get(AlbumSync, album_id)
    if row is None:
        raise HTTPException(404, "Album inconnu (lancez d'abord une synchro pour peupler la liste)")
    row.enabled = payload.enabled
    db.flush()
    if payload.enabled:
        # poll_albums creates the Google album (if needed) and materializes membership.
        enqueue(db, JobType.POLL_ALBUMS, dedupe_key="poll_albums", priority=1)
    return AlbumOut(
        immich_album_id=row.immich_album_id,
        immich_album_name=row.immich_album_name,
        asset_count=row.asset_count,
        enabled=row.enabled,
        google_album_id=row.google_album_id,
        last_membership_sync=row.last_membership_sync,
    )


@router.get("/google-albums", response_model=list[GoogleAlbumOut])
async def list_google_albums(db: Session = Depends(get_db)) -> list[GoogleAlbumOut]:
    try:
        client = get_google_client(db)
    except NotConfigured as e:
        raise HTTPException(400, str(e)) from e
    albums = await client.list_albums()
    return [
        GoogleAlbumOut(
            id=a.get("id"),
            title=a.get("title"),
            media_items_count=a.get("mediaItemsCount"),
            is_writeable=a.get("isWriteable"),
        )
        for a in albums
    ]


@router.post("/sync-now")
def sync_now(db: Session = Depends(get_db)) -> dict[str, str]:
    enqueue(db, JobType.POLL_IMMICH, dedupe_key="poll_immich", priority=2)
    enqueue(db, JobType.POLL_ALBUMS, dedupe_key="poll_albums", priority=2)
    return {"status": "enqueued"}
