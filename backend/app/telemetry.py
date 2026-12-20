"""Structured logging and request correlation.

Rules enforced here:
* every log line is a single JSON object;
* every line carries the current ``request_id``;
* payload-bearing keys (SQL, rows, binds, tokens, passwords, DSNs) are dropped by
  :func:`log_event` before they reach a handler.

The formatter never touches request bodies — it only records what a caller passes to
``log_event`` plus standard record metadata.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

REQUEST_ID_HEADER = "X-Request-Id"
_REQUEST_ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{8,64}$")

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_BANNED_FIELDS = frozenset(
    {"password", "token", "secret", "sql", "rows", "bind", "binds", "dsn", "authorization"}
)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": request_id_var.get(),
        }
        extra_fields = getattr(record, "fields", None)
        if isinstance(extra_fields, dict):
            payload.update(extra_fields)
        if record.exc_info:
            payload["exc_type"] = record.exc_info[0].__name__ if record.exc_info[0] else None
        return json.dumps(payload, default=str, separators=(",", ":"))


def configure_logging(level: str = "INFO") -> None:
    """Attach the JSON handler once; keep any handlers another tool installed."""
    root = logging.getLogger()
    if not any(isinstance(handler.formatter, JsonFormatter) for handler in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    root.setLevel(level.upper())


def log_event(event: str, **fields: object) -> None:
    safe: dict[str, object] = {}
    redacted: list[str] = []
    for key, value in fields.items():
        if key.lower() in _BANNED_FIELDS:
            redacted.append(key)
            continue
        safe[key] = value
    if redacted:
        safe["redacted_fields"] = sorted(redacted)
    logging.getLogger("querybot").info(event, extra={"fields": safe})


class RequestIdMiddleware(BaseHTTPMiddleware):
    """Accept a sane inbound request id, otherwise generate one, and echo it back."""

    async def dispatch(self, request: Request, call_next) -> Response:
        inbound = request.headers.get(REQUEST_ID_HEADER)
        request_id = inbound if inbound and _REQUEST_ID_PATTERN.match(inbound) else uuid.uuid4().hex
        token = request_id_var.set(request_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            route = request.scope.get("route")
            log_event(
                "http.request",
                method=request.method,
                path_template=getattr(route, "path", None) or "<unmatched>",
                status_code=response.status_code,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
                auth_kind=getattr(request.state, "auth_kind", None),
            )
        finally:
            request_id_var.reset(token)
        response.headers[REQUEST_ID_HEADER] = request_id
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response
