"""Stable error vocabulary and the single API error envelope."""

from __future__ import annotations

from enum import StrEnum

from fastapi.responses import JSONResponse
from starlette.requests import Request

from app.telemetry import request_id_var


class ErrorCode(StrEnum):
    UNAUTHENTICATED = "UNAUTHENTICATED"
    FORBIDDEN = "FORBIDDEN"
    NOT_FOUND = "NOT_FOUND"
    INVALID_ARGS = "INVALID_ARGS"
    CONFLICT = "CONFLICT"
    AMBIGUOUS = "AMBIGUOUS"
    STALE_CATALOG = "STALE_CATALOG"
    INTERNAL = "INTERNAL"
    SOURCE_UNAVAILABLE = "SOURCE_UNAVAILABLE"
    SQL_POLICY = "SQL_POLICY"
    SQL_SYNTAX = "SQL_SYNTAX"
    SQL_TIMEOUT = "SQL_TIMEOUT"
    INVESTIGATION_TIMEOUT = "INVESTIGATION_TIMEOUT"
    INVESTIGATION_TOKEN_LIMIT = "INVESTIGATION_TOKEN_LIMIT"
    MODEL_TIMEOUT = "MODEL_TIMEOUT"
    MODEL_UNAVAILABLE = "MODEL_UNAVAILABLE"
    RESPONSE_INCOMPLETE = "RESPONSE_INCOMPLETE"
    QUERY_CAP = "QUERY_CAP"
    CANCELLED = "CANCELLED"
    RATE_LIMITED = "RATE_LIMITED"


DEFAULT_STATUS: dict[ErrorCode, int] = {
    ErrorCode.UNAUTHENTICATED: 401,
    ErrorCode.FORBIDDEN: 403,
    ErrorCode.NOT_FOUND: 404,
    ErrorCode.INVALID_ARGS: 422,
    ErrorCode.CONFLICT: 409,
    ErrorCode.AMBIGUOUS: 409,
    ErrorCode.STALE_CATALOG: 409,
    ErrorCode.INTERNAL: 500,
    ErrorCode.SOURCE_UNAVAILABLE: 503,
    ErrorCode.SQL_POLICY: 422,
    ErrorCode.SQL_SYNTAX: 422,
    ErrorCode.SQL_TIMEOUT: 504,
    ErrorCode.INVESTIGATION_TIMEOUT: 504,
    ErrorCode.INVESTIGATION_TOKEN_LIMIT: 422,
    ErrorCode.MODEL_TIMEOUT: 504,
    ErrorCode.MODEL_UNAVAILABLE: 503,
    ErrorCode.RESPONSE_INCOMPLETE: 502,
    ErrorCode.QUERY_CAP: 422,
    ErrorCode.CANCELLED: 409,
    ErrorCode.RATE_LIMITED: 429,
}


class AppError(Exception):
    """Domain error that always renders as the public envelope."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code or DEFAULT_STATUS[code]


def error_response(
    request: Request,
    code: ErrorCode,
    message: str,
    status_code: int | None = None,
    *,
    details: list[dict[str, object]] | None = None,
) -> JSONResponse:
    body: dict[str, object] = {
        "error": {
            "code": str(code),
            "message": message,
            "request_id": request_id_var.get(),
        }
    }
    if details:
        body["error"]["details"] = details  # type: ignore[index]
    return JSONResponse(
        status_code=status_code or DEFAULT_STATUS[code],
        content=body,
        headers={"X-Request-Id": request_id_var.get()},
    )
