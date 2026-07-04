"""SQLite-backed persistent job queue with retries, backoff, and crash recovery."""

from __future__ import annotations

import json
import random
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Job, JobStatus, utcnow

STALE_LOCK_SECONDS = 600
BACKOFF_BASE_SECONDS = 5
BACKOFF_MAX_SECONDS = 3600


class QuotaExceeded(Exception):
    """Raised by a handler when the daily Google quota is exhausted; job is requeued for tomorrow."""

    def __init__(self, run_after: datetime):
        self.run_after = run_after


def enqueue(
    session: Session,
    job_type: str,
    payload: dict | None = None,
    *,
    dedupe_key: str | None = None,
    priority: int = 0,
    run_after: datetime | None = None,
    max_attempts: int = 6,
) -> Job | None:
    """Insert a job. If a live job with the same dedupe_key exists, return it without duplicating."""
    if dedupe_key:
        existing = session.scalar(select(Job).where(Job.dedupe_key == dedupe_key))
        if existing is not None:
            if existing.status in (JobStatus.QUEUED, JobStatus.RUNNING):
                return existing
            # A dead/finished job holds the key; drop it so we can re-enqueue.
            session.delete(existing)
            session.flush()
    job = Job(
        type=job_type,
        payload=json.dumps(payload or {}),
        dedupe_key=dedupe_key,
        priority=priority,
        run_after=run_after or utcnow(),
        max_attempts=max_attempts,
    )
    session.add(job)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        return session.scalar(select(Job).where(Job.dedupe_key == dedupe_key))
    return job


def reclaim_stale(session: Session) -> int:
    threshold = utcnow() - timedelta(seconds=STALE_LOCK_SECONDS)
    stale = session.scalars(
        select(Job).where(Job.status == JobStatus.RUNNING, Job.locked_at < threshold)
    ).all()
    for job in stale:
        job.status = JobStatus.QUEUED
        job.locked_at = None
    if stale:
        session.flush()
    return len(stale)


def claim_next(session: Session) -> Job | None:
    """Claim one runnable job (marks it RUNNING). Returns None if nothing is due."""
    reclaim_stale(session)
    now = utcnow()
    job = session.scalars(
        select(Job)
        .where(Job.status == JobStatus.QUEUED, Job.run_after <= now)
        .order_by(Job.priority.desc(), Job.run_after.asc(), Job.id.asc())
        .limit(1)
    ).first()
    if job is None:
        return None
    job.status = JobStatus.RUNNING
    job.locked_at = now
    session.flush()
    return job


def complete(session: Session, job: Job) -> None:
    """Success: remove the job (frees its dedupe_key). History lives in SyncEvent."""
    session.delete(job)


def requeue_quota(session: Session, job: Job, run_after: datetime) -> None:
    """Quota exhausted: requeue without consuming an attempt."""
    job.status = JobStatus.QUEUED
    job.locked_at = None
    job.run_after = run_after


def fail(session: Session, job: Job, error: str) -> None:
    """Transient failure: increment attempts and back off, or dead-letter when exhausted."""
    job.attempts += 1
    job.last_error = error[:2000]
    job.locked_at = None
    if job.attempts >= job.max_attempts:
        job.status = JobStatus.DEAD
    else:
        delay = min(BACKOFF_BASE_SECONDS * (2 ** job.attempts), BACKOFF_MAX_SECONDS)
        delay += random.uniform(0, delay * 0.25)  # jitter
        job.status = JobStatus.QUEUED
        job.run_after = datetime.now(UTC) + timedelta(seconds=delay)


def payload_of(job: Job) -> dict:
    try:
        return json.loads(job.payload or "{}")
    except json.JSONDecodeError:
        return {}
