"""Sanitized connector errors; backend exceptions must not leak SQL or credentials."""
from app.contracts.errors import AppError, ErrorCode


class ConnectorError(AppError):
    pass


def map_oracle_error(exc: Exception) -> ConnectorError:
    error = exc.args[0] if exc.args else None
    code = getattr(error, "code", None)
    if code == 942:
        return ConnectorError(ErrorCode.FORBIDDEN, "object access denied")
    if code == 1013:
        return ConnectorError(ErrorCode.CANCELLED, "query cancelled")
    if code in {904, 907, 923, 933, 936}:
        return ConnectorError(ErrorCode.SQL_SYNTAX, "query syntax or identifier is invalid")
    if getattr(error, "full_code", None) in {"DPY-4024", "DPI-1067"}:
        return ConnectorError(ErrorCode.SQL_TIMEOUT, "query timed out")
    return ConnectorError(ErrorCode.SOURCE_UNAVAILABLE, "datasource unavailable")


def map_duckdb_error(exc: Exception) -> ConnectorError:
    return ConnectorError(ErrorCode.SOURCE_UNAVAILABLE, "datasource operation failed")
