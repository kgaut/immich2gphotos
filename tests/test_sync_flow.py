"""End-to-end sync-logic tests driving the real queue+worker with fake API clients."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.core import worker
from app.core.sync import handle_poll_albums
from app.db import session_scope
from app.integrations.immich import ImmichAsset
from app.models import AlbumMembership, AlbumSync, AssetMapping, AssetStatus, Settings
from tests.conftest import FakeImmichClient


def _asset(aid, *, checksum, name=None, atype="IMAGE", trashed=False, ts=None) -> ImmichAsset:
    ts = ts or datetime(2026, 7, 1, tzinfo=UTC)
    return ImmichAsset(
        id=aid,
        type=atype,
        original_file_name=name or f"{aid}.jpg",
        checksum=checksum,
        mime_type="image/jpeg",
        file_created_at=ts,
        updated_at=ts,
        is_trashed=trashed,
        is_archived=False,
    )


def _asset_json(aid, *, checksum, name=None, atype="IMAGE") -> dict:
    return {
        "id": aid,
        "type": atype,
        "originalFileName": name or f"{aid}.jpg",
        "checksum": checksum,
        "fileCreatedAt": "2026-07-01T00:00:00.000Z",
        "updatedAt": "2026-07-01T00:00:00.000Z",
        "isTrashed": False,
        "isArchived": False,
    }


def _enable_auto_sync():
    with session_scope() as s:
        s.get(Settings, 1).auto_sync_enabled = True


async def _drain(max_iter=500):
    for _ in range(max_iter):
        if not await worker.run_once():
            return
    raise RuntimeError("drain did not settle")


async def test_new_photos_upload_and_create(patch_clients):
    set_immich, google = patch_clients
    set_immich(FakeImmichClient(assets=[_asset("a1", checksum="c1"), _asset("a2", checksum="c2")]))
    _enable_auto_sync()

    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()

    with session_scope() as s:
        for aid in ("a1", "a2"):
            m = s.get(AssetMapping, aid)
            assert m.status == AssetStatus.CREATED
            assert m.google_media_item_id is not None
    assert len(google.uploaded) == 2
    assert len(google.created) == 2


async def test_checksum_dedup_across_polls(patch_clients):
    set_immich, google = patch_clients
    _enable_auto_sync()

    # First poll: a1 (checksum c1) gets uploaded + created.
    set_immich(FakeImmichClient(assets=[_asset("a1", checksum="c1", ts=datetime(2026, 7, 1, tzinfo=UTC))]))
    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()
    assert len(google.uploaded) == 1

    # Second poll: a3 has the SAME checksum -> linked to a1's media item, NOT re-uploaded.
    set_immich(FakeImmichClient(assets=[_asset("a3", checksum="c1", ts=datetime(2026, 7, 2, tzinfo=UTC))]))
    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()

    with session_scope() as s:
        a1 = s.get(AssetMapping, "a1")
        a3 = s.get(AssetMapping, "a3")
        assert a3.status == AssetStatus.CREATED
        assert a3.google_media_item_id == a1.google_media_item_id
    assert len(google.uploaded) == 1  # no second upload


async def test_tombstone_prevents_reupload(patch_clients):
    set_immich, google = patch_clients
    _enable_auto_sync()

    set_immich(FakeImmichClient(assets=[_asset("a1", checksum="c1", ts=datetime(2026, 7, 1, tzinfo=UTC))]))
    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()

    # a1 is now trashed in Immich.
    set_immich(FakeImmichClient(assets=[_asset("a1", checksum="c1", trashed=True, ts=datetime(2026, 7, 2, tzinfo=UTC))]))
    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()
    with session_scope() as s:
        assert s.get(AssetMapping, "a1").status == AssetStatus.TOMBSTONED

    # a1 reappears untrashed (e.g. re-added by a third party) -> must NOT be re-uploaded.
    set_immich(FakeImmichClient(assets=[_asset("a1", checksum="c1", trashed=False, ts=datetime(2026, 7, 3, tzinfo=UTC))]))
    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()
    assert len(google.uploaded) == 1  # still just the original upload


async def test_album_sync_creates_and_populates(patch_clients):
    set_immich, google = patch_clients
    with session_scope() as s:
        s.add(AlbumSync(immich_album_id="alb1", immich_album_name="Vacances", enabled=True))

    set_immich(
        FakeImmichClient(
            albums=[{"id": "alb1", "albumName": "Vacances", "assetCount": 2}],
            album_assets={"alb1": [_asset_json("p1", checksum="k1"), _asset_json("p2", checksum="k2")]},
        )
    )
    with session_scope() as s:
        await handle_poll_albums(s)
    await _drain()

    with session_scope() as s:
        row = s.get(AlbumSync, "alb1")
        assert row.google_album_id is not None
        mems = s.query(AlbumMembership).filter_by(immich_album_id="alb1").all()
        assert len(mems) == 2
        assert all(m.added_to_google for m in mems)
    assert google.albums == ["galbum-Vacances"]
    # Both media items were added to the google album.
    added = [mid for _, ids in google.album_adds for mid in ids]
    assert len(added) == 2


async def test_deletion_propagation_removes_from_album_only(patch_clients):
    set_immich, google = patch_clients
    with session_scope() as s:
        s.add(AlbumSync(immich_album_id="alb1", immich_album_name="Vacances", enabled=True))
        s.get(Settings, 1).propagate_deletions = True

    set_immich(
        FakeImmichClient(
            albums=[{"id": "alb1", "albumName": "Vacances", "assetCount": 1}],
            album_assets={"alb1": [_asset_json("p1", checksum="k1")]},
        )
    )
    with session_scope() as s:
        await handle_poll_albums(s)
    await _drain()
    assert len(google.created) == 1

    # p1 deleted in Immich -> propagate removes it from the app-created album (photo itself stays).
    set_immich(
        FakeImmichClient(
            assets=[_asset("p1", checksum="k1", trashed=True, ts=datetime(2026, 7, 5, tzinfo=UTC))],
            albums=[{"id": "alb1", "albumName": "Vacances", "assetCount": 0}],
        )
    )
    _enable_auto_sync()
    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()

    assert len(google.album_removes) == 1
    with session_scope() as s:
        assert s.get(AssetMapping, "p1").status == AssetStatus.TOMBSTONED
        mem = s.query(AlbumMembership).filter_by(immich_asset_id="p1").first()
        assert mem.removed_from_google is True


@pytest.mark.parametrize("videos_enabled", [True, False])
async def test_sync_videos_toggle(patch_clients, videos_enabled):
    set_immich, google = patch_clients
    _enable_auto_sync()
    with session_scope() as s:
        s.get(Settings, 1).sync_videos = videos_enabled
    set_immich(FakeImmichClient(assets=[_asset("v1", checksum="vc", atype="VIDEO", name="v1.mp4")]))
    with session_scope() as s:
        from app.core.sync import handle_poll_immich

        await handle_poll_immich(s)
    await _drain()
    expected = 1 if videos_enabled else 0
    assert len(google.created) == expected
