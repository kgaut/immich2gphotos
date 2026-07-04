"""FastAPI application: API + static frontend, background worker and scheduler."""

from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.core.scheduler import enqueue_poll_immich, start_scheduler
from app.core.worker import worker_loop
from app.db import init_db
from app.routes import api_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("immich2gphotos")

WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"

_PLACEHOLDER = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<title>immich2gphotos</title></head><body style="font-family:sans-serif;max-width:640px;margin:3rem auto">
<h1>immich2gphotos</h1>
<p>L'API tourne sur <code>/api</code>. Le frontend n'est pas encore compilé.</p>
<p>Compilez-le avec <code>cd web &amp;&amp; npm install &amp;&amp; npm run build</code>, ou utilisez l'image Docker.</p>
</body></html>"""


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    (get_settings().data_dir / "tmp").mkdir(parents=True, exist_ok=True)

    app.state.scheduler = start_scheduler()
    app.state.stop_event = asyncio.Event()
    app.state.worker_task = asyncio.create_task(worker_loop(app.state.stop_event))

    # Kick an initial poll so a freshly-configured instance starts syncing without waiting.
    enqueue_poll_immich()

    log.info("Application démarrée")
    try:
        yield
    finally:
        app.state.stop_event.set()
        app.state.scheduler.shutdown(wait=False)
        try:
            await asyncio.wait_for(app.state.worker_task, timeout=15)
        except (TimeoutError, asyncio.CancelledError):
            app.state.worker_task.cancel()
        log.info("Application arrêtée")


app = FastAPI(title="immich2gphotos", version="0.1.0", lifespan=lifespan)
app.include_router(api_router)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


if WEB_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(WEB_DIST), html=True), name="static")
else:

    @app.get("/", response_class=HTMLResponse)
    def index() -> str:
        return _PLACEHOLDER
