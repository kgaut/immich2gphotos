"""Google Photos Library API client (append-only) + OAuth helpers.

Post-2025-03-31 the API only permits managing content the app itself created. We use:
  - POST /v1/uploads                       (raw byte upload -> upload token)
  - POST /v1/mediaItems:batchCreate        (create media items, <=50 per call)
  - POST /v1/albums                        (create album)
  - POST /v1/albums/{id}:batchAddMediaItems    (<=50 per call)
  - POST /v1/albums/{id}:batchRemoveMediaItems (<=50 per call; only items we added)
  - GET  /v1/albums                        (list ONLY app-created albums)

Note: the API cannot DELETE media items or albums. "Deletion propagation" can only remove an
item from an app-created album; the underlying photo stays in the user's Google Photos library.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
from google.auth.exceptions import RefreshError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow

from app.config import get_settings

API_BASE = "https://photoslibrary.googleapis.com/v1"
UPLOAD_URL = f"{API_BASE}/uploads"
TOKEN_URI = "https://oauth2.googleapis.com/token"
AUTH_URI = "https://accounts.google.com/o/oauth2/auth"

BATCH_LIMIT = 50


class GoogleAuthError(RuntimeError):
    """Raised when the refresh token is invalid/expired (needs re-consent)."""


def _client_config() -> dict[str, Any]:
    s = get_settings()
    return {
        "web": {
            "client_id": s.google_client_id,
            "client_secret": s.google_client_secret,
            "auth_uri": AUTH_URI,
            "token_uri": TOKEN_URI,
            "redirect_uris": [s.redirect_uri],
        }
    }


def build_flow(state: str | None = None) -> Flow:
    s = get_settings()
    flow = Flow.from_client_config(
        _client_config(), scopes=list(s.google_scopes), state=state
    )
    flow.redirect_uri = s.redirect_uri
    return flow


def authorization_url() -> tuple[str, str]:
    flow = build_flow()
    url, state = flow.authorization_url(
        access_type="offline", prompt="consent", include_granted_scopes="true"
    )
    return url, state


@dataclass
class ExchangedToken:
    refresh_token: str | None
    access_token: str
    expiry: datetime | None
    scope: str | None


def exchange_code(code: str, state: str | None = None) -> ExchangedToken:
    flow = build_flow(state=state)
    flow.fetch_token(code=code)
    creds = flow.credentials
    return ExchangedToken(
        refresh_token=creds.refresh_token,
        access_token=creds.token,
        expiry=_aware(creds.expiry),
        scope=" ".join(creds.scopes) if creds.scopes else None,
    )


def refresh_access_token(refresh_token: str) -> tuple[str, datetime | None]:
    """Return (access_token, expiry). Raises GoogleAuthError on invalid_grant."""
    s = get_settings()
    creds = Credentials(
        token=None,
        refresh_token=refresh_token,
        token_uri=TOKEN_URI,
        client_id=s.google_client_id,
        client_secret=s.google_client_secret,
        scopes=list(s.google_scopes),
    )
    try:
        creds.refresh(Request())
    except RefreshError as e:
        raise GoogleAuthError(str(e)) from e
    return creds.token, _aware(creds.expiry)


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


class GooglePhotosClient:
    def __init__(self, access_token: str, timeout: float = 120.0):
        self._token = access_token
        self._timeout = timeout

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={"Authorization": f"Bearer {self._token}"}, timeout=self._timeout
        )

    async def upload_file(self, file_path: Path, mime_type: str, file_name: str) -> str:
        """Upload raw bytes, return an upload token (valid ~1 day)."""
        headers = {
            "Content-type": "application/octet-stream",
            "X-Goog-Upload-Content-Type": mime_type or "application/octet-stream",
            "X-Goog-Upload-Protocol": "raw",
            "X-Goog-Upload-File-Name": file_name,
        }
        with file_path.open("rb") as f:
            async with self._client() as c:
                r = await c.post(UPLOAD_URL, headers=headers, content=f)
                r.raise_for_status()
                return r.text.strip()

    async def media_batch_create(
        self, items: list[dict[str, str]], album_id: str | None = None
    ) -> list[dict[str, Any]]:
        """items: list of {uploadToken, fileName, description?}. Max 50. Returns per-item results."""
        new_items = []
        for it in items[:BATCH_LIMIT]:
            simple = {"fileName": it["fileName"], "uploadToken": it["uploadToken"]}
            entry: dict[str, Any] = {"simpleMediaItem": simple}
            if it.get("description"):
                entry["description"] = it["description"]
            new_items.append(entry)
        body: dict[str, Any] = {"newMediaItems": new_items}
        if album_id:
            body["albumId"] = album_id
        async with self._client() as c:
            r = await c.post(f"{API_BASE}/mediaItems:batchCreate", json=body)
            r.raise_for_status()
            return r.json().get("newMediaItemResults", [])

    async def album_create(self, title: str) -> dict[str, Any]:
        async with self._client() as c:
            r = await c.post(f"{API_BASE}/albums", json={"album": {"title": title}})
            r.raise_for_status()
            return r.json()

    async def album_batch_add(self, album_id: str, media_item_ids: list[str]) -> None:
        async with self._client() as c:
            for i in range(0, len(media_item_ids), BATCH_LIMIT):
                chunk = media_item_ids[i : i + BATCH_LIMIT]
                r = await c.post(
                    f"{API_BASE}/albums/{album_id}:batchAddMediaItems",
                    json={"mediaItemIds": chunk},
                )
                r.raise_for_status()

    async def album_batch_remove(self, album_id: str, media_item_ids: list[str]) -> None:
        async with self._client() as c:
            for i in range(0, len(media_item_ids), BATCH_LIMIT):
                chunk = media_item_ids[i : i + BATCH_LIMIT]
                r = await c.post(
                    f"{API_BASE}/albums/{album_id}:batchRemoveMediaItems",
                    json={"mediaItemIds": chunk},
                )
                r.raise_for_status()

    async def list_albums(self) -> list[dict[str, Any]]:
        """List albums created by this app (the only ones the API returns)."""
        albums: list[dict[str, Any]] = []
        page_token: str | None = None
        async with self._client() as c:
            while True:
                params = {"pageSize": 50, "excludeNonAppCreatedData": True}
                if page_token:
                    params["pageToken"] = page_token
                r = await c.get(f"{API_BASE}/albums", params=params)
                r.raise_for_status()
                data = r.json()
                albums.extend(data.get("albums", []))
                page_token = data.get("nextPageToken")
                if not page_token:
                    break
        return albums
