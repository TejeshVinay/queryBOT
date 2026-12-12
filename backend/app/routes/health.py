"""Health and readiness endpoints.

Liveness must never touch dependencies; readiness may (but must not require credentials).
"""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter(tags=["health"])


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """Liveness only."""
    return {"status": "ok"}
