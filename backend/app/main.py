"""Application factory.

Wiring order matters: logging and middleware first, then routers. No database
connection is opened at import time or at app construction; readiness checks own that.
"""

from __future__ import annotations

import asyncio
import logging
import sys
from contextlib import asynccontextmanager
from threading import Event

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.staticfiles import StaticFiles

from app.auth import build_verifier
from app.analytical_jobs import AnalyticalJobs
from app.analytical_worker import SUPPORTED_PLATFORMS
from app.contracts.errors import AppError, ErrorCode, error_response
from app.routes import health_router, me_router
from app.routes.sources import router as sources_router
from app.routes.conversations import router as conversations_router
from app.routes.artifacts import router as artifacts_router
from app.routes.rule_imports import router as rule_imports_router
from app.routes.grouping import router as grouping_router
from app.routes.datasets import router as datasets_router
from app.routes.reports import router as reports_router
from app.routes.business_documents import router as business_documents_router
from app.settings import Settings, get_settings
from app.telemetry import RequestIdMiddleware, configure_logging

API_PREFIX = "/api"

_LOGGER = logging.getLogger("querybot")


def _http_status_to_code(status_code: int) -> ErrorCode:
    if status_code == 401:
        return ErrorCode.UNAUTHENTICATED
    if status_code == 403:
        return ErrorCode.FORBIDDEN
    if status_code == 404:
        return ErrorCode.NOT_FOUND
    if status_code == 409:
        return ErrorCode.CONFLICT
    if 400 <= status_code < 500:
        return ErrorCode.INVALID_ARGS
    return ErrorCode.INTERNAL


async def _app_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    return error_response(request, exc.code, exc.message, exc.status_code)


async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    details = [
        {
            "loc": [str(part) for part in error.get("loc", ())],
            "msg": str(error.get("msg", "invalid value")),
        }
        for error in exc.errors()
    ]
    return error_response(
        request,
        ErrorCode.INVALID_ARGS,
        "request validation failed",
        details=details,
    )


async def _http_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    code = _http_status_to_code(exc.status_code)
    message = "not found" if exc.status_code == 404 else str(exc.detail)
    return error_response(request, code, message, exc.status_code)


async def _unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    route = request.scope.get("route")
    path_template = getattr(route, "path", None) or "<unmatched>"
    _LOGGER.error(
        "unhandled_error",
        extra={
            "fields": {"path_template": path_template, "error_type": type(exc).__name__}
        },
    )
    return error_response(request, ErrorCode.INTERNAL, "internal error")


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    configure_logging(resolved.log_level)

    @asynccontextmanager
    async def lifespan(_app):
        if not resolved.is_local or sys.platform not in SUPPORTED_PLATFORMS:
            yield
            return
        stopping = Event()
        wake = asyncio.Event()

        async def service_jobs():
            jobs = AnalyticalJobs(resolved)
            while not stopping.is_set():
                try:
                    await asyncio.to_thread(jobs.dispatch_one, stopping)
                    pause = 2
                except Exception as exc:
                    _LOGGER.warning("analytical_job_dispatch_error", extra={"fields": {"error_type": type(exc).__name__}})
                    pause = 10
                try:
                    await asyncio.wait_for(wake.wait(), timeout=pause)
                except TimeoutError:
                    pass

        runner = asyncio.create_task(service_jobs())
        try:
            yield
        finally:
            stopping.set()
            wake.set()
            await runner

    app = FastAPI(title="QueryBOT API", version="0.1.0", lifespan=lifespan)
    app.state.settings = resolved
    app.state.verifier = build_verifier(resolved)
    if resolved.local_prototype:
        from app.routes.connections import router as connections_router
        app.include_router(connections_router, prefix=API_PREFIX)

    app.add_middleware(RequestIdMiddleware)
    app.include_router(health_router, prefix=API_PREFIX)
    app.include_router(me_router, prefix=API_PREFIX)
    app.include_router(sources_router, prefix=API_PREFIX)
    app.include_router(conversations_router, prefix=API_PREFIX)
    app.include_router(artifacts_router, prefix=API_PREFIX)
    app.include_router(rule_imports_router, prefix=API_PREFIX)
    app.include_router(grouping_router, prefix=API_PREFIX)
    app.include_router(datasets_router, prefix=API_PREFIX)
    app.include_router(reports_router, prefix=API_PREFIX)
    app.include_router(business_documents_router, prefix=API_PREFIX)

    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(Exception, _unhandled_exception_handler)
    if resolved.frontend_dist:
        app.mount("/", StaticFiles(directory=resolved.frontend_dist, html=True), name="frontend")
    return app


app = create_app()
