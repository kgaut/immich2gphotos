"""Global settings endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.core.scheduler import reschedule_poll_immich
from app.db import get_db
from app.models import Settings
from app.schemas import SettingsIn, SettingsOut

router = APIRouter(tags=["settings"])


def _to_out(s: Settings) -> SettingsOut:
    return SettingsOut(
        auto_sync_enabled=s.auto_sync_enabled,
        sync_videos=s.sync_videos,
        include_archived=s.include_archived,
        propagate_deletions=s.propagate_deletions,
        poll_interval_sec=s.poll_interval_sec,
        daily_quota_limit=s.daily_quota_limit,
    )


@router.get("/settings", response_model=SettingsOut)
def get_settings_endpoint(db: Session = Depends(get_db)) -> SettingsOut:
    return _to_out(db.get(Settings, 1))


@router.put("/settings", response_model=SettingsOut)
def update_settings(payload: SettingsIn, request: Request, db: Session = Depends(get_db)) -> SettingsOut:
    s = db.get(Settings, 1)
    data = payload.model_dump(exclude_none=True)
    interval_changed = False
    for key, value in data.items():
        if key == "poll_interval_sec" and value != s.poll_interval_sec:
            interval_changed = True
        setattr(s, key, value)
    db.flush()
    if interval_changed:
        scheduler = getattr(request.app.state, "scheduler", None)
        if scheduler is not None:
            reschedule_poll_immich(scheduler, s.poll_interval_sec)
    return _to_out(s)
