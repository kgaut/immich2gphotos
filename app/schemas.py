"""Pydantic request/response models for the API."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel


class SettingsIn(BaseModel):
    auto_sync_enabled: bool | None = None
    sync_videos: bool | None = None
    include_archived: bool | None = None
    propagate_deletions: bool | None = None
    poll_interval_sec: int | None = None
    daily_quota_limit: int | None = None


class SettingsOut(BaseModel):
    auto_sync_enabled: bool
    sync_videos: bool
    include_archived: bool
    propagate_deletions: bool
    poll_interval_sec: int
    daily_quota_limit: int


class ImmichIn(BaseModel):
    base_url: str
    api_key: str


class ConnectionStatus(BaseModel):
    immich_status: str
    immich_base_url: str | None
    immich_last_error: str | None
    google_connected: bool
    google_email: str | None
    google_reauth_needed: bool
    google_configured: bool  # whether GOOGLE_CLIENT_ID/SECRET are set in env


class AlbumOut(BaseModel):
    immich_album_id: str
    immich_album_name: str | None
    asset_count: int
    enabled: bool
    google_album_id: str | None
    last_membership_sync: datetime | None


class AlbumToggleIn(BaseModel):
    enabled: bool


class GoogleAlbumOut(BaseModel):
    id: str
    title: str | None
    media_items_count: str | None
    is_writeable: bool | None


class EventOut(BaseModel):
    ts: datetime
    level: str
    message: str
    immich_asset_id: str | None
    immich_album_id: str | None


class QueueStats(BaseModel):
    queued: int
    running: int
    dead: int


class AssetStats(BaseModel):
    total: int
    created: int
    pending: int
    uploading: int
    tombstoned: int
    failed: int


class StatusOut(BaseModel):
    connections: ConnectionStatus
    settings: SettingsOut
    queue: QueueStats
    assets: AssetStats
    quota_used_today: int
    quota_limit: int
    last_sync_cursor: datetime | None
    recent_events: list[EventOut]
