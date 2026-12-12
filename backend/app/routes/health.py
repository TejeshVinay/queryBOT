"""Health and readiness endpoints.

Liveness must never touch dependencies; readiness may (but must not require credentials).
The readiness body deliberately contains no connection details.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from app.db import get_engine, ping
from app.settings import Settings
from app.telemetry import log_event

router = APIRouter(tags=["health"])


def worker_isolated(settings: Settings) -> bool:
    """True when the host can enforce the worker isolation required by the plan.

    ``task02`` replaces this with the full policy check (rlimits + startup refusal).
    """
    return os.name == "posix" and not settings.allow_unisolated_worker


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness only."""
    return {"status": "ok"}


@router.get("/readyz")
def readyz(request: Request) -> JSONResponse:
    settings: Settings = request.app.state.settings
    isolated = worker_isolated(settings)
    try:
        ping(get_engine(settings))
    except Exception as exc:  # noqa: BLE001 - readiness must not raise
        log_event("readyz.db_error", error_type=type(exc).__name__)
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "db": "error", "worker_isolated": isolated},
        )
    if not settings.is_local and not isolated:
        # Non-local environments must not receive traffic until task02 enforces the
        # isolation policy. Fail closed rather than advertise readiness without it.
        log_event("readyz.worker_isolation_missing", env=settings.env)
        return JSONResponse(
            status_code=503,
            content={"status": "unavailable", "db": "ok", "worker_isolated": False},
        )
    return JSONResponse(
        status_code=200,
        content={"status": "ready", "db": "ok", "worker_isolated": isolated},
    )
