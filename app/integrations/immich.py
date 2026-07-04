"""Async Immich REST client (there is no official Python SDK).

Auth is a static API key sent in the `x-api-key` header. Endpoints used:
  - GET  /api/server/about            (connection test)
  - POST /api/search/metadata         (incremental asset search, paginated)
  - GET  /api/assets/{id}/original    (download original bytes, streamed)
  - GET  /api/albums                  (list albums, no assets)
  - GET  /api/albums/{id}             (album with assets)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx


def parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    v = value.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def to_iso(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class ImmichAsset:
    id: str
    type: str  # IMAGE | VIDEO
    original_file_name: str
    checksum: str | None
    mime_type: str | None
    file_created_at: datetime | None
    updated_at: datetime | None
    is_trashed: bool
    is_archived: bool

    @classmethod
    def from_json(cls, a: dict[str, Any]) -> ImmichAsset:
        exif = a.get("exifInfo") or {}
        return cls(
            id=a["id"],
            type=a.get("type", "IMAGE"),
            original_file_name=a.get("originalFileName") or a["id"],
            checksum=a.get("checksum"),
            mime_type=a.get("originalMimeType") or exif.get("mimeType"),
            file_created_at=parse_dt(a.get("fileCreatedAt")),
            updated_at=parse_dt(a.get("updatedAt")),
            is_trashed=bool(a.get("isTrashed")),
            is_archived=bool(a.get("isArchived")),
        )


class ImmichError(RuntimeError):
    pass


class ImmichClient:
    def __init__(self, base_url: str, api_key: str, timeout: float = 60.0):
        self.api_base = self._normalize(base_url)
        self._headers = {"x-api-key": api_key, "Accept": "application/json"}
        self._timeout = timeout

    @staticmethod
    def _normalize(base_url: str) -> str:
        b = base_url.strip().rstrip("/")
        if not b.endswith("/api"):
            b = b + "/api"
        return b

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.api_base, headers=self._headers, timeout=self._timeout)

    async def test(self) -> dict[str, Any]:
        async with self._client() as c:
            r = await c.get("/server/about")
            if r.status_code == 401:
                raise ImmichError("Clé API refusée (401)")
            r.raise_for_status()
            return r.json()

    async def search_assets_page(
        self,
        *,
        updated_after: datetime | None,
        page: int,
        size: int = 1000,
        with_deleted: bool = True,
        with_archived: bool = False,
        asset_type: str | None = None,
    ) -> tuple[list[ImmichAsset], int | None]:
        body: dict[str, Any] = {
            "order": "asc",
            "page": page,
            "size": size,
            "withDeleted": with_deleted,
            "withArchived": with_archived,
        }
        if updated_after is not None:
            body["updatedAfter"] = to_iso(updated_after)
        if asset_type is not None:
            body["type"] = asset_type
        async with self._client() as c:
            r = await c.post("/search/metadata", json=body)
            r.raise_for_status()
            data = r.json().get("assets", {})
        items = [ImmichAsset.from_json(a) for a in data.get("items", [])]
        next_page_raw = data.get("nextPage")
        next_page = int(next_page_raw) if next_page_raw not in (None, "") else None
        return items, next_page

    async def iter_assets(
        self,
        *,
        updated_after: datetime | None,
        with_archived: bool = False,
    ):
        page: int | None = 1
        while page is not None:
            items, page = await self.search_assets_page(
                updated_after=updated_after, page=page, with_archived=with_archived
            )
            for a in items:
                yield a

    async def download_to_file(self, asset_id: str, dest: Path) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        async with self._client() as c:
            async with c.stream("GET", f"/assets/{asset_id}/original") as r:
                r.raise_for_status()
                with dest.open("wb") as f:
                    async for chunk in r.aiter_bytes(chunk_size=1 << 20):
                        f.write(chunk)

    async def get_albums(self) -> list[dict[str, Any]]:
        async with self._client() as c:
            r = await c.get("/albums")
            r.raise_for_status()
            return r.json()

    async def get_album_info(self, album_id: str) -> dict[str, Any]:
        async with self._client() as c:
            r = await c.get(f"/albums/{album_id}", params={"withoutAssets": "false"})
            r.raise_for_status()
            return r.json()
