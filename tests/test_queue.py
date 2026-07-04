from __future__ import annotations

from app.core.queue import claim_next, complete, enqueue, fail
from app.db import session_scope
from app.models import Job, JobStatus, JobType


def test_dedupe_key_prevents_duplicates():
    with session_scope() as s:
        a = enqueue(s, JobType.POLL_IMMICH, dedupe_key="poll_immich")
        b = enqueue(s, JobType.POLL_IMMICH, dedupe_key="poll_immich")
        assert a.id == b.id
    with session_scope() as s:
        assert s.query(Job).count() == 1


def test_claim_and_complete_frees_dedupe_key():
    with session_scope() as s:
        enqueue(s, JobType.POLL_IMMICH, dedupe_key="poll_immich")
    with session_scope() as s:
        job = claim_next(s)
        assert job is not None
        assert job.status == JobStatus.RUNNING
        complete(s, job)
    with session_scope() as s:
        assert s.query(Job).count() == 0
        # key is free again
        enqueue(s, JobType.POLL_IMMICH, dedupe_key="poll_immich")
        assert s.query(Job).count() == 1


def test_fail_backoff_then_dead():
    with session_scope() as s:
        job = enqueue(s, JobType.UPLOAD_ASSET, {"immich_asset_id": "x"}, max_attempts=2)
        jid = job.id
    with session_scope() as s:
        fail(s, s.get(Job, jid), "boom")
        assert s.get(Job, jid).status == JobStatus.QUEUED
        assert s.get(Job, jid).attempts == 1
    with session_scope() as s:
        fail(s, s.get(Job, jid), "boom again")
        assert s.get(Job, jid).status == JobStatus.DEAD
