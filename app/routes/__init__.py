"""Aggregate API router."""

from __future__ import annotations

from fastapi import APIRouter

from app.routes import albums, google_auth, immich, settings, status

api_router = APIRouter(prefix="/api")
api_router.include_router(settings.router)
api_router.include_router(immich.router)
api_router.include_router(google_auth.router)
api_router.include_router(albums.router)
api_router.include_router(status.router)
