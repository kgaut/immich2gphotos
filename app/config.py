"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Secret used to derive the token-encryption key.
    app_secret: str = "insecure-dev-secret-change-me"

    # Google OAuth client credentials.
    google_client_id: str = ""
    google_client_secret: str = ""

    # Public URL of this app (used to build the OAuth redirect URI).
    public_base_url: str = "http://localhost:8000"

    # Storage.
    data_dir: Path = Path("./data")

    # Server bind.
    host: str = "0.0.0.0"
    port: int = 8000

    # Google Photos OAuth scopes. appendonly = upload + create/append to app-created albums;
    # readonly.appcreateddata = read back only what this app created (needed to list our albums).
    google_scopes: tuple[str, ...] = (
        "https://www.googleapis.com/auth/photoslibrary.appendonly",
        "https://www.googleapis.com/auth/photoslibrary.readonly.appcreateddata",
    )

    @property
    def database_url(self) -> str:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{(self.data_dir / 'immich2gphotos.db').resolve()}"

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_base_url.rstrip('/')}/api/google/callback"

    @property
    def google_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret)


@lru_cache
def get_settings() -> Settings:
    return Settings()
