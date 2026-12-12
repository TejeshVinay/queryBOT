"""Application factory.

Wiring order matters: logging and middleware first, then routers. No database
connection is opened at import time or at app construction; readiness checks own that.
"""

from __future__ import annotations

from fastapi import APIRouter, FastAPI

from app.settings import Settings, get_settings

API_PREFIX = "/api"


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    app = FastAPI(title="QueryBOT API", version="0.1.0")
    app.state.settings = resolved

    api = APIRouter(prefix=API_PREFIX)

    @api.get("/healthz")
    def healthz() -> dict[str, str]:
        """Liveness only. Must not touch the database or any external service."""
        return {"status": "ok"}

    app.include_router(api)
    return app


app = create_app()
