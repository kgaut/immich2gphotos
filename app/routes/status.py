"""Aggregate status: connections, queue, asset stats, quota, recent events."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import quota
from app.db import get_db
from app.models import (
    AssetMapping,
    AssetStatus,
    ImmichConnection,
    Job,
    JobStatus,
    Settings,
    SyncEvent,
)
from app.routes.settings import _to_out
from app.schemas import (
    AssetStats,
    EventOut,
    QueueStats,
    StatusOut,
)
from app.services import build_connection_status

router = APIRouter(tags=["status"])


def _count(db: Session, model, *conds) -> int:
    stmt = select(func.count()).select_from(model)
    for c in conds:
        stmt = stmt.where(c)
    return db.scalar(stmt) or 0


@router.get("/status", response_model=StatusOut)
def get_status(db: Session = Depends(get_db)) -> StatusOut:
    settings = db.get(Settings, 1)
    conn = db.get(ImmichConnection, 1)

    queue = QueueStats(
        queued=_count(db, Job, Job.status == JobStatus.QUEUED),
        running=_count(db, Job, Job.status == JobStatus.RUNNING),
        dead=_count(db, Job, Job.status == JobStatus.DEAD),
    )
    assets = AssetStats(
        total=_count(db, AssetMapping),
        created=_count(db, AssetMapping, AssetMapping.status == AssetStatus.CREATED),
        pending=_count(db, AssetMapping, AssetMapping.status == AssetStatus.PENDING),
        uploading=_count(db, AssetMapping, AssetMapping.status == AssetStatus.UPLOADING),
        tombstoned=_count(db, AssetMapping, AssetMapping.status == AssetStatus.TOMBSTONED),
        failed=_count(db, AssetMapping, AssetMapping.status == AssetStatus.FAILED),
    )
    events = db.scalars(select(SyncEvent).order_by(SyncEvent.id.desc()).limit(50)).all()

    return StatusOut(
        connections=build_connection_status(db),
        settings=_to_out(settings),
        queue=queue,
        assets=assets,
        quota_used_today=quota.used_today(db),
        quota_limit=settings.daily_quota_limit,
        last_sync_cursor=conn.last_sync_cursor if conn else None,
        recent_events=[
            EventOut(
                ts=e.ts,
                level=e.level,
                message=e.message,
                immich_asset_id=e.immich_asset_id,
                immich_album_id=e.immich_album_id,
            )
            for e in events
        ],
    )
