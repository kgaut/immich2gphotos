"""Single async worker that drains the job queue."""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC

from sqlalchemy.orm import Session

from app.core import sync
from app.core.queue import (
    QuotaExceeded,
    claim_next,
    complete,
    fail,
    payload_of,
    requeue_quota,
)
from app.db import session_scope
from app.models import Job, JobType
from app.services import NotConfigured

log = logging.getLogger("immich2gphotos.worker")

IDLE_SLEEP_SECONDS = 2.0


async def _dispatch(session: Session, job_type: str, payload: dict) -> None:
    if job_type == JobType.POLL_IMMICH:
        await sync.handle_poll_immich(session)
    elif job_type == JobType.POLL_ALBUMS:
        await sync.handle_poll_albums(session)
    elif job_type == JobType.UPLOAD_ASSET:
        await sync.handle_upload_asset(session, payload["immich_asset_id"])
    elif job_type == JobType.BATCH_CREATE:
        await sync.handle_batch_create(session)
    elif job_type == JobType.ADD_TO_ALBUM:
        await sync.handle_add_to_album(session, payload["immich_album_id"])
    elif job_type == JobType.REMOVE_FROM_ALBUM:
        await sync.handle_remove_from_album(session, payload["immich_asset_id"])
    else:
        raise ValueError(f"Type de job inconnu: {job_type}")


async def run_once() -> bool:
    """Claim and run one job. Returns False when nothing was due."""
    with session_scope() as s:
        job = claim_next(s)
        if job is None:
            return False
        job_id, job_type, payload = job.id, job.type, payload_of(job)

    try:
        with session_scope() as s:
            await _dispatch(s, job_type, payload)
            job = s.get(Job, job_id)
            if job is not None:
                complete(s, job)
        return True
    except QuotaExceeded as q:
        run_after = q.run_after.astimezone(UTC).replace(tzinfo=None)
        with session_scope() as s:
            job = s.get(Job, job_id)
            if job is not None:
                requeue_quota(s, job, run_after)
        log.info("Quota Google épuisé; job %s reporté à %s", job_type, run_after)
        return True
    except NotConfigured as e:
        # Missing Immich/Google connection: back off without spamming; treat as transient.
        with session_scope() as s:
            job = s.get(Job, job_id)
            if job is not None:
                fail(s, job, f"NotConfigured: {e}")
        return True
    except Exception as e:  # noqa: BLE001
        log.exception("Job %s a échoué", job_type)
        with session_scope() as s:
            job = s.get(Job, job_id)
            if job is not None:
                fail(s, job, repr(e))
            sync.log_event(s, "error", f"Job {job_type} en échec: {e}")
        return True


async def worker_loop(stop_event: asyncio.Event) -> None:
    log.info("Worker démarré")
    while not stop_event.is_set():
        try:
            did_work = await run_once()
        except Exception:  # noqa: BLE001
            log.exception("Boucle worker: erreur inattendue")
            did_work = False
        if not did_work:
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=IDLE_SLEEP_SECONDS)
            except TimeoutError:
                pass
    log.info("Worker arrêté")
