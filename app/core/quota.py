"""Daily Google API quota token-bucket, persisted in QuotaCounter.

Google resets quota at midnight US/Pacific and allows ~10k requests/day. We keep a margin
(daily_quota_limit, default 9000). When exhausted, dependent jobs are requeued for the next
Pacific midnight so a large initial backlog spreads over several days automatically.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models import QuotaCounter, Settings

PACIFIC = ZoneInfo("America/Los_Angeles")


def pacific_day(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return now.astimezone(PACIFIC).strftime("%Y-%m-%d")


def next_pacific_midnight_utc(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    local = now.astimezone(PACIFIC)
    tomorrow = (local + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return tomorrow.astimezone(UTC)


def _limit(session: Session) -> int:
    s = session.get(Settings, 1)
    return s.daily_quota_limit if s else 9000


def used_today(session: Session) -> int:
    row = session.get(QuotaCounter, pacific_day())
    return row.google_calls if row else 0


def remaining(session: Session) -> int:
    return max(0, _limit(session) - used_today(session))


def try_consume(session: Session, n: int = 1) -> bool:
    """Reserve `n` Google calls for today. Returns False if it would exceed the daily limit."""
    day = pacific_day()
    row = session.get(QuotaCounter, day)
    if row is None:
        row = QuotaCounter(day=day, google_calls=0)
        session.add(row)
        session.flush()
    if row.google_calls + n > _limit(session):
        return False
    row.google_calls += n
    session.flush()
    return True
