"""API router aggregation. Route modules stay thin; services own behaviour."""

from app.routes.health import router as health_router

__all__ = ["health_router"]
