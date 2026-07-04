from __future__ import annotations

from datetime import UTC, datetime

from app.core import quota
from app.db import session_scope
from app.models import Settings


def test_try_consume_respects_limit():
    with session_scope() as s:
        s.get(Settings, 1).daily_quota_limit = 3
    with session_scope() as s:
        assert quota.try_consume(s, 2) is True
        assert quota.used_today(s) == 2
        assert quota.try_consume(s, 2) is False  # would exceed 3
        assert quota.try_consume(s, 1) is True   # exactly 3
        assert quota.remaining(s) == 0


def test_next_pacific_midnight_is_in_future():
    now = datetime(2026, 7, 4, 12, 0, tzinfo=UTC)
    nxt = quota.next_pacific_midnight_utc(now)
    assert nxt > now
    # Pacific midnight in July (PDT, UTC-7) is 07:00 UTC.
    assert nxt.hour == 7


def test_pacific_day_format():
    now = datetime(2026, 7, 4, 3, 0, tzinfo=UTC)  # 2026-07-03 20:00 PDT
    assert quota.pacific_day(now) == "2026-07-03"
