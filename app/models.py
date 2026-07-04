"""SQLAlchemy ORM models (SQLite)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def utcnow() -> datetime:
    return datetime.now(UTC)


class Base(DeclarativeBase):
    pass


# --- Job status / asset status constants -------------------------------------------------

class JobStatus:
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"       # transient failure, will be retried
    DEAD = "dead"           # exhausted retries


class JobType:
    POLL_IMMICH = "poll_immich"
    POLL_ALBUMS = "poll_albums"
    UPLOAD_ASSET = "upload_asset"
    BATCH_CREATE = "batch_create"
    ADD_TO_ALBUM = "add_to_album"
    REMOVE_FROM_ALBUM = "remove_from_album"


class AssetStatus:
    PENDING = "pending"       # known, not yet uploaded
    UPLOADING = "uploading"   # bytes uploaded, has upload_token, awaiting batchCreate
    UPLOADED = "uploaded"     # alias of UPLOADING kept for clarity in coalescer
    CREATED = "created"       # mediaItem created in Google Photos
    FAILED = "failed"
    TOMBSTONED = "tombstoned"  # deleted in Immich; never re-upload


# --- Singletons --------------------------------------------------------------------------

class Settings(Base):
    __tablename__ = "settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    auto_sync_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    sync_videos: Mapped[bool] = mapped_column(Boolean, default=True)
    include_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    propagate_deletions: Mapped[bool] = mapped_column(Boolean, default=False)
    poll_interval_sec: Mapped[int] = mapped_column(Integer, default=300)
    daily_quota_limit: Mapped[int] = mapped_column(Integer, default=9000)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class ImmichConnection(Base):
    __tablename__ = "immich_connection"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    base_url: Mapped[str | None] = mapped_column(String(512))
    api_key_enc: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="unconfigured")  # unconfigured|ok|error
    last_error: Mapped[str | None] = mapped_column(Text)
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime)
    # High-water mark: the max asset updatedAt already processed (incremental cursor).
    last_sync_cursor: Mapped[datetime | None] = mapped_column(DateTime)


class GoogleAuth(Base):
    __tablename__ = "google_auth"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    access_token_expiry: Mapped[datetime | None] = mapped_column(DateTime)
    scope: Mapped[str | None] = mapped_column(Text)
    google_email: Mapped[str | None] = mapped_column(String(255))
    connected_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_refresh_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Set when a refresh fails with invalid_grant -> drives the "re-auth needed" banner
    # (the 7-day refresh-token expiry in OAuth "Testing" mode).
    refresh_failed_at: Mapped[datetime | None] = mapped_column(DateTime)


# --- Sync state --------------------------------------------------------------------------

class AssetMapping(Base):
    __tablename__ = "asset_mapping"

    immich_asset_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    checksum: Mapped[str | None] = mapped_column(String(128), index=True)
    google_media_item_id: Mapped[str | None] = mapped_column(String(255))
    upload_token: Mapped[str | None] = mapped_column(Text)  # transient, cleared after batchCreate
    upload_token_at: Mapped[datetime | None] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(24), default=AssetStatus.PENDING, index=True)
    asset_type: Mapped[str | None] = mapped_column(String(16))  # IMAGE | VIDEO
    original_file_name: Mapped[str | None] = mapped_column(String(512))
    mime_type: Mapped[str | None] = mapped_column(String(128))
    file_created_at: Mapped[datetime | None] = mapped_column(DateTime)
    tombstoned: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    error_message: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AlbumSync(Base):
    __tablename__ = "album_sync"

    immich_album_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    immich_album_name: Mapped[str | None] = mapped_column(String(512))
    asset_count: Mapped[int] = mapped_column(Integer, default=0)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    google_album_id: Mapped[str | None] = mapped_column(String(255))
    last_membership_sync: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class AlbumMembership(Base):
    __tablename__ = "album_membership"
    __table_args__ = (UniqueConstraint("immich_album_id", "immich_asset_id", name="uq_membership"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    immich_album_id: Mapped[str] = mapped_column(String(64), index=True)
    immich_asset_id: Mapped[str] = mapped_column(String(64), index=True)
    added_to_google: Mapped[bool] = mapped_column(Boolean, default=False)
    removed_from_google: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class Job(Base):
    __tablename__ = "job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String(32), index=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")  # JSON
    status: Mapped[str] = mapped_column(String(16), default=JobStatus.QUEUED, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=6)
    run_after: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    locked_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error: Mapped[str | None] = mapped_column(Text)
    dedupe_key: Mapped[str | None] = mapped_column(String(255), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class QuotaCounter(Base):
    __tablename__ = "quota_counter"

    day: Mapped[str] = mapped_column(String(10), primary_key=True)  # YYYY-MM-DD (US/Pacific)
    google_calls: Mapped[int] = mapped_column(Integer, default=0)


class SyncEvent(Base):
    __tablename__ = "sync_event"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    level: Mapped[str] = mapped_column(String(8), default="info")  # info | warn | error
    message: Mapped[str] = mapped_column(Text)
    immich_asset_id: Mapped[str | None] = mapped_column(String(64))
    immich_album_id: Mapped[str | None] = mapped_column(String(64))


# func is imported for potential use in queries; keep the reference explicit for linters.
__all__ = [
    "Base",
    "Settings",
    "ImmichConnection",
    "GoogleAuth",
    "AssetMapping",
    "AlbumSync",
    "AlbumMembership",
    "Job",
    "QuotaCounter",
    "SyncEvent",
    "JobStatus",
    "JobType",
    "AssetStatus",
    "utcnow",
    "func",
]
