"""Sync job handlers: detection, upload, album materialization, dedup, tombstones, deletions.

All handlers are async and operate on a single SQLAlchemy Session. They raise QuotaExceeded to
request a next-day requeue, or any other exception to trigger transient retry/backoff. Job
lifecycle (complete/fail/requeue) is owned by the worker.
"""

from __future__ import annotations

import math
import mimetypes
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core import quota
from app.core.queue import QuotaExceeded, enqueue
from app.integrations.immich import ImmichAsset, ImmichClient
from app.models import (
    AlbumMembership,
    AlbumSync,
    AssetMapping,
    AssetStatus,
    ImmichConnection,
    JobType,
    Settings,
    SyncEvent,
    utcnow,
)
from app.services import get_google_access_token, get_google_client, get_immich_client

UPLOAD_TOKEN_MAX_AGE_SECONDS = 20 * 3600  # tokens expire ~24h; refresh well before

_EXTRA_MIME = {".heic": "image/heic", ".heif": "image/heif", ".dng": "image/x-adobe-dng"}


def _now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _naive(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(UTC).replace(tzinfo=None)
    return dt


def log_event(
    session: Session,
    level: str,
    message: str,
    *,
    asset_id: str | None = None,
    album_id: str | None = None,
) -> None:
    session.add(
        SyncEvent(level=level, message=message, immich_asset_id=asset_id, immich_album_id=album_id)
    )


def _guess_mime(filename: str | None, fallback: str | None) -> str:
    if fallback:
        return fallback
    if filename:
        ext = Path(filename).suffix.lower()
        if ext in _EXTRA_MIME:
            return _EXTRA_MIME[ext]
        guessed, _ = mimetypes.guess_type(filename)
        if guessed:
            return guessed
    return "application/octet-stream"


def _tmp_path(asset_id: str) -> Path:
    d = get_settings().data_dir / "tmp"
    return d / f"{asset_id}"


def _token_fresh(m: AssetMapping) -> bool:
    if not m.upload_token or not m.upload_token_at:
        return False
    age = (_now_naive() - _naive(m.upload_token_at)).total_seconds()
    return age < UPLOAD_TOKEN_MAX_AGE_SECONDS


def _ensure_mapping(session: Session, asset: ImmichAsset) -> AssetMapping:
    m = session.get(AssetMapping, asset.id)
    if m is None:
        m = AssetMapping(immich_asset_id=asset.id, status=AssetStatus.PENDING)
        session.add(m)
    m.checksum = asset.checksum
    m.asset_type = asset.type
    m.original_file_name = asset.original_file_name
    m.mime_type = asset.mime_type
    m.file_created_at = _naive(asset.file_created_at)
    return m


def _has_enabled_albums(session: Session) -> bool:
    return session.scalar(select(func.count()).select_from(AlbumSync).where(AlbumSync.enabled)) > 0


# --- poll_immich -------------------------------------------------------------------------

async def handle_poll_immich(session: Session) -> None:
    settings = session.get(Settings, 1)
    conn = session.get(ImmichConnection, 1)
    if settings is None or conn is None:
        return
    # Album-only assets are picked up by poll_albums; poll_immich only matters for global auto-sync.
    if not settings.auto_sync_enabled:
        return

    client = get_immich_client(session)
    cursor = _naive(conn.last_sync_cursor)
    max_seen = cursor
    count = 0
    async for asset in client.iter_assets(
        updated_after=cursor, with_archived=settings.include_archived
    ):
        u = _naive(asset.updated_at)
        if u and (max_seen is None or u > max_seen):
            max_seen = u
        _process_asset(session, asset, settings)
        count += 1
        if count % 200 == 0:
            session.flush()
    session.flush()
    if max_seen and (cursor is None or max_seen > cursor):
        conn.last_sync_cursor = max_seen
        session.flush()


def _process_asset(session: Session, asset: ImmichAsset, settings: Settings) -> None:
    m = session.get(AssetMapping, asset.id)

    if asset.is_trashed:
        _handle_deleted_asset(session, asset, settings, m)
        return

    if m is not None and m.status in (AssetStatus.CREATED, AssetStatus.TOMBSTONED):
        return
    if m is not None and m.tombstoned:
        return
    if asset.is_archived and not settings.include_archived:
        return
    if asset.type == "VIDEO" and not settings.sync_videos:
        return

    # Checksum dedup: the same bytes already live in Google Photos under another Immich id.
    if asset.checksum:
        twin = session.scalar(
            select(AssetMapping)
            .where(
                AssetMapping.checksum == asset.checksum,
                AssetMapping.google_media_item_id.isnot(None),
            )
            .limit(1)
        )
        if twin is not None:
            m = _ensure_mapping(session, asset)
            m.google_media_item_id = twin.google_media_item_id
            m.status = AssetStatus.CREATED
            log_event(session, "info", f"Dédupliqué {asset.original_file_name}", asset_id=asset.id)
            return

    m = _ensure_mapping(session, asset)
    if m.status != AssetStatus.UPLOADING:
        m.status = AssetStatus.PENDING
    enqueue(
        session,
        JobType.UPLOAD_ASSET,
        {"immich_asset_id": asset.id},
        dedupe_key=f"upload:{asset.id}",
    )


def _handle_deleted_asset(
    session: Session, asset: ImmichAsset, settings: Settings, m: AssetMapping | None
) -> None:
    if m is None or m.tombstoned:
        return
    m.tombstoned = True
    m.status = AssetStatus.TOMBSTONED
    log_event(session, "info", f"Suppression détectée: {asset.original_file_name}", asset_id=asset.id)
    if settings.propagate_deletions and m.google_media_item_id:
        enqueue(
            session,
            JobType.REMOVE_FROM_ALBUM,
            {"immich_asset_id": asset.id},
            dedupe_key=f"remove:{asset.id}",
        )


# --- upload_asset ------------------------------------------------------------------------

async def handle_upload_asset(session: Session, asset_id: str) -> None:
    m = session.get(AssetMapping, asset_id)
    if m is None or m.tombstoned or m.status == AssetStatus.TOMBSTONED:
        return
    if m.status == AssetStatus.CREATED and m.google_media_item_id:
        return
    if m.status == AssetStatus.UPLOADING and _token_fresh(m):
        enqueue(session, JobType.BATCH_CREATE, dedupe_key="batch_create")
        return

    # Fail fast if Google is not connected (raises before we download bytes).
    get_google_access_token(session)
    client = get_immich_client(session)

    tmp = _tmp_path(asset_id)
    try:
        await client.download_to_file(asset_id, tmp)
        if not quota.try_consume(session, 1):
            raise QuotaExceeded(quota.next_pacific_midnight_utc())
        gclient = get_google_client(session)
        mime = _guess_mime(m.original_file_name, m.mime_type)
        upload_token = await gclient.upload_file(tmp, mime, m.original_file_name or asset_id)
    finally:
        tmp.unlink(missing_ok=True)

    m.upload_token = upload_token
    m.upload_token_at = utcnow()
    m.status = AssetStatus.UPLOADING
    session.flush()
    enqueue(session, JobType.BATCH_CREATE, dedupe_key="batch_create")


# --- batch_create (coalescer) ------------------------------------------------------------

async def handle_batch_create(session: Session) -> None:
    rows = session.scalars(
        select(AssetMapping)
        .where(AssetMapping.status == AssetStatus.UPLOADING, AssetMapping.upload_token.isnot(None))
        .limit(50)
    ).all()
    fresh = [r for r in rows if _token_fresh(r)]
    for r in rows:
        if r not in fresh:  # stale token -> re-upload
            r.upload_token = None
            r.status = AssetStatus.PENDING
            enqueue(
                session,
                JobType.UPLOAD_ASSET,
                {"immich_asset_id": r.immich_asset_id},
                dedupe_key=f"upload:{r.immich_asset_id}",
            )
    session.flush()
    if not fresh:
        return

    if not quota.try_consume(session, 1):
        raise QuotaExceeded(quota.next_pacific_midnight_utc())
    gclient = get_google_client(session)
    items = [
        {"uploadToken": r.upload_token, "fileName": r.original_file_name or r.immich_asset_id}
        for r in fresh
    ]
    results = await gclient.media_batch_create(items)

    created_ids: list[str] = []
    for r, res in zip(fresh, results, strict=False):
        status = res.get("status") or {}
        code = status.get("code", 0)
        media_item = res.get("mediaItem") or {}
        if code in (0, None) and media_item.get("id"):
            r.google_media_item_id = media_item["id"]
            r.status = AssetStatus.CREATED
            r.upload_token = None
            r.error_message = None
            created_ids.append(r.immich_asset_id)
        else:
            r.attempts += 1
            r.upload_token = None
            r.status = AssetStatus.PENDING
            r.error_message = status.get("message", "batchCreate a échoué")
            enqueue(
                session,
                JobType.UPLOAD_ASSET,
                {"immich_asset_id": r.immich_asset_id},
                dedupe_key=f"upload:{r.immich_asset_id}",
            )
    session.flush()
    if created_ids:
        log_event(session, "info", f"{len(created_ids)} média(s) créé(s) sur Google Photos")
        _enqueue_album_adds(session, created_ids)

    # Drain remaining uploaded rows in a follow-up batch.
    remaining = session.scalar(
        select(func.count())
        .select_from(AssetMapping)
        .where(AssetMapping.status == AssetStatus.UPLOADING, AssetMapping.upload_token.isnot(None))
    )
    if remaining:
        enqueue(session, JobType.BATCH_CREATE, dedupe_key="batch_create")


def _enqueue_album_adds(session: Session, asset_ids: list[str]) -> None:
    album_ids = set(
        session.scalars(
            select(AlbumMembership.immich_album_id).where(
                AlbumMembership.immich_asset_id.in_(asset_ids),
                AlbumMembership.added_to_google.is_(False),
            )
        ).all()
    )
    for aid in album_ids:
        row = session.get(AlbumSync, aid)
        if row and row.enabled and row.google_album_id:
            enqueue(
                session,
                JobType.ADD_TO_ALBUM,
                {"immich_album_id": aid},
                dedupe_key=f"addalbum:{aid}",
            )


# --- poll_albums + reconcile -------------------------------------------------------------

async def handle_poll_albums(session: Session) -> None:
    client = get_immich_client(session)
    albums = await client.get_albums()
    for alb in albums:
        aid = alb["id"]
        row = session.get(AlbumSync, aid)
        if row is None:
            row = AlbumSync(immich_album_id=aid)
            session.add(row)
        row.immich_album_name = alb.get("albumName") or alb.get("name")
        row.asset_count = alb.get("assetCount", row.asset_count or 0)
    session.flush()

    enabled = session.scalars(select(AlbumSync).where(AlbumSync.enabled)).all()
    for row in enabled:
        await _reconcile_album(session, client, row)


async def _reconcile_album(session: Session, client: ImmichClient, row: AlbumSync) -> None:
    if not row.google_album_id:
        if not quota.try_consume(session, 1):
            raise QuotaExceeded(quota.next_pacific_midnight_utc())
        gclient = get_google_client(session)
        created = await gclient.album_create(row.immich_album_name or "Immich album")
        row.google_album_id = created.get("id")
        session.flush()
        log_event(
            session, "info", f"Album Google créé: {row.immich_album_name}", album_id=row.immich_album_id
        )

    info = await client.get_album_info(row.immich_album_id)
    settings = session.get(Settings, 1)
    for a in info.get("assets", []):
        asset = ImmichAsset.from_json(a)
        if asset.is_trashed:
            continue
        mem = session.scalar(
            select(AlbumMembership).where(
                AlbumMembership.immich_album_id == row.immich_album_id,
                AlbumMembership.immich_asset_id == asset.id,
            )
        )
        if mem is None:
            session.add(
                AlbumMembership(immich_album_id=row.immich_album_id, immich_asset_id=asset.id)
            )
        if asset.type == "VIDEO" and not settings.sync_videos:
            continue
        m = session.get(AssetMapping, asset.id)
        if m and (m.tombstoned or m.status == AssetStatus.CREATED):
            continue
        m = _ensure_mapping(session, asset)
        if m.status != AssetStatus.UPLOADING:
            m.status = AssetStatus.PENDING
        enqueue(
            session,
            JobType.UPLOAD_ASSET,
            {"immich_asset_id": asset.id},
            dedupe_key=f"upload:{asset.id}",
        )
    session.flush()
    row.last_membership_sync = utcnow()
    enqueue(
        session,
        JobType.ADD_TO_ALBUM,
        {"immich_album_id": row.immich_album_id},
        dedupe_key=f"addalbum:{row.immich_album_id}",
    )


# --- add_to_album ------------------------------------------------------------------------

async def handle_add_to_album(session: Session, immich_album_id: str) -> None:
    row = session.get(AlbumSync, immich_album_id)
    if not row or not row.enabled or not row.google_album_id:
        return
    mems = session.scalars(
        select(AlbumMembership).where(
            AlbumMembership.immich_album_id == immich_album_id,
            AlbumMembership.added_to_google.is_(False),
            AlbumMembership.removed_from_google.is_(False),
        )
    ).all()
    to_add: list[str] = []
    pairs: list[AlbumMembership] = []
    for mem in mems:
        m = session.get(AssetMapping, mem.immich_asset_id)
        if m and m.status == AssetStatus.CREATED and m.google_media_item_id and not m.tombstoned:
            to_add.append(m.google_media_item_id)
            pairs.append(mem)
    if not to_add:
        return
    n_calls = math.ceil(len(to_add) / 50)
    if not quota.try_consume(session, n_calls):
        raise QuotaExceeded(quota.next_pacific_midnight_utc())
    gclient = get_google_client(session)
    await gclient.album_batch_add(row.google_album_id, to_add)
    for mem in pairs:
        mem.added_to_google = True
    session.flush()
    log_event(
        session,
        "info",
        f"{len(to_add)} média(s) ajouté(s) à l'album Google {row.immich_album_name}",
        album_id=immich_album_id,
    )


# --- remove_from_album (deletion propagation) --------------------------------------------

async def handle_remove_from_album(session: Session, immich_asset_id: str) -> None:
    settings = session.get(Settings, 1)
    if not settings or not settings.propagate_deletions:
        return
    m = session.get(AssetMapping, immich_asset_id)
    if not m or not m.google_media_item_id:
        return
    mems = session.scalars(
        select(AlbumMembership).where(
            AlbumMembership.immich_asset_id == immich_asset_id,
            AlbumMembership.added_to_google.is_(True),
            AlbumMembership.removed_from_google.is_(False),
        )
    ).all()
    if not mems:
        return
    by_album: dict[str, list[AlbumMembership]] = {}
    for mem in mems:
        row = session.get(AlbumSync, mem.immich_album_id)
        if row and row.google_album_id:
            by_album.setdefault(row.google_album_id, []).append(mem)
    if not by_album:
        return
    if not quota.try_consume(session, len(by_album)):
        raise QuotaExceeded(quota.next_pacific_midnight_utc())
    gclient = get_google_client(session)
    for gid, mlist in by_album.items():
        await gclient.album_batch_remove(gid, [m.google_media_item_id])
        for mem in mlist:
            mem.removed_from_google = True
    session.flush()
    log_event(
        session,
        "info",
        f"Retiré des albums Google (la photo reste dans Google Photos): {m.original_file_name}",
        asset_id=immich_asset_id,
    )
