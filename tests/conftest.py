"""Test fixtures: isolated SQLite DB per test and fake Immich/Google clients."""

from __future__ import annotations

import os
from datetime import UTC, datetime
from pathlib import Path

import pytest

os.environ.setdefault("APP_SECRET", "test-secret")


@pytest.fixture(scope="session", autouse=True)
def _configure_data_dir(tmp_path_factory):
    data_dir = tmp_path_factory.mktemp("data")
    os.environ["DATA_DIR"] = str(data_dir)

    import app.config as config
    import app.db as db

    config.get_settings.cache_clear()
    db._engine = None
    db._SessionLocal = None
    yield


@pytest.fixture(autouse=True)
def _fresh_db():
    from app.db import get_engine, init_db
    from app.models import Base

    Base.metadata.drop_all(bind=get_engine())
    init_db()
    yield


def aware(y, mo, d, h=0, mi=0, s=0) -> datetime:
    return datetime(y, mo, d, h, mi, s, tzinfo=UTC)


# --- Fakes -------------------------------------------------------------------------------

class FakeImmichClient:
    def __init__(self, assets=None, albums=None, album_assets=None):
        self._assets = assets or []
        self._albums = albums or []
        self._album_assets = album_assets or {}

    async def iter_assets(self, *, updated_after=None, with_archived=False):
        for a in self._assets:
            yield a

    async def download_to_file(self, asset_id, dest: Path):
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"fake-bytes-" + asset_id.encode())

    async def get_albums(self):
        return self._albums

    async def get_album_info(self, album_id):
        return {"id": album_id, "assets": self._album_assets.get(album_id, [])}


class FakeGoogleClient:
    def __init__(self):
        self.uploaded = []
        self.created = []
        self.album_adds = []
        self.album_removes = []
        self.albums = []
        self._counter = 0

    async def upload_file(self, file_path, mime_type, file_name):
        self.uploaded.append(file_name)
        return f"uploadtoken-{file_name}"

    async def media_batch_create(self, items, album_id=None):
        results = []
        for it in items:
            self._counter += 1
            mid = f"gmid-{self._counter}"
            self.created.append((it["fileName"], mid))
            results.append({"status": {"code": 0}, "mediaItem": {"id": mid}})
        return results

    async def album_create(self, title):
        gid = f"galbum-{title}"
        self.albums.append(gid)
        return {"id": gid, "title": title}

    async def album_batch_add(self, album_id, media_item_ids):
        self.album_adds.append((album_id, list(media_item_ids)))

    async def album_batch_remove(self, album_id, media_item_ids):
        self.album_removes.append((album_id, list(media_item_ids)))

    async def list_albums(self):
        return [{"id": a, "title": a} for a in self.albums]


@pytest.fixture
def patch_clients(monkeypatch):
    """Patch sync's client factories with in-memory fakes. Returns (set_immich, google)."""
    import app.core.sync as sync

    google = FakeGoogleClient()
    holder = {"immich": FakeImmichClient()}

    monkeypatch.setattr(sync, "get_immich_client", lambda s: holder["immich"])
    monkeypatch.setattr(sync, "get_google_client", lambda s: google)
    monkeypatch.setattr(sync, "get_google_access_token", lambda s: "fake-access-token")

    def set_immich(client):
        holder["immich"] = client

    return set_immich, google
