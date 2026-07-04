"""APScheduler-driven periodic enqueueing of poll jobs."""

from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.core.queue import enqueue
from app.db import session_scope
from app.models import JobType, Settings

log = logging.getLogger("immich2gphotos.scheduler")

_POLL_IMMICH_ID = "poll_immich_tick"
_POLL_ALBUMS_ID = "poll_albums_tick"


def enqueue_poll_immich() -> None:
    with session_scope() as s:
        enqueue(s, JobType.POLL_IMMICH, dedupe_key="poll_immich", priority=1)


def enqueue_poll_albums() -> None:
    with session_scope() as s:
        enqueue(s, JobType.POLL_ALBUMS, dedupe_key="poll_albums", priority=1)


def _poll_interval() -> int:
    with session_scope() as s:
        settings = s.get(Settings, 1)
        return settings.poll_interval_sec if settings else 300


def start_scheduler() -> AsyncIOScheduler:
    scheduler = AsyncIOScheduler(timezone="UTC")
    interval = _poll_interval()
    scheduler.add_job(
        enqueue_poll_immich, "interval", seconds=interval, id=_POLL_IMMICH_ID, replace_existing=True
    )
    scheduler.add_job(
        enqueue_poll_albums, "interval", minutes=60, id=_POLL_ALBUMS_ID, replace_existing=True
    )
    scheduler.start()
    log.info("Scheduler démarré (poll Immich toutes les %ss)", interval)
    return scheduler


def reschedule_poll_immich(scheduler: AsyncIOScheduler, seconds: int) -> None:
    scheduler.reschedule_job(_POLL_IMMICH_ID, trigger="interval", seconds=seconds)
    log.info("Poll Immich reprogrammé toutes les %ss", seconds)
