"""Database engine, session factory, and schema bootstrap."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models import Base, GoogleAuth, ImmichConnection
from app.models import Settings as SettingsRow

_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def _make_engine() -> Engine:
    engine = create_engine(
        get_settings().database_url,
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _record):  # noqa: ANN001
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA busy_timeout=5000")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    return engine


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = _make_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)
    return _SessionLocal


@contextmanager
def session_scope() -> Iterator[Session]:
    """Context manager yielding a session that commits on success, rolls back on error."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def get_db() -> Iterator[Session]:
    """FastAPI dependency."""
    with session_scope() as session:
        yield session


def init_db() -> None:
    """Create tables (idempotent) and ensure singleton rows exist.

    The initial schema is bootstrapped here via create_all; Alembic (see alembic/) is wired to
    the same metadata for any subsequent migrations.
    """
    Base.metadata.create_all(bind=get_engine())
    with session_scope() as s:
        if s.get(SettingsRow, 1) is None:
            s.add(SettingsRow(id=1))
        if s.scalar(select(ImmichConnection).limit(1)) is None:
            s.add(ImmichConnection(id=1))
        if s.scalar(select(GoogleAuth).limit(1)) is None:
            s.add(GoogleAuth(id=1))
