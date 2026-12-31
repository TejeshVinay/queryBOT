"""SQL fragments for approved grouping. Only catalog identifiers enter these fragments."""
from app.connectors.base import Dialect
from app.connectors.duckdb import DuckDBConnector
from app.connectors.oracle import OracleConnector
from app.connectors.sqlite import SQLiteConnector
from app.contracts.errors import AppError, ErrorCode


def grouping_dialect(connector):
    if isinstance(connector, SQLiteConnector):
        return Dialect.SQLITE
    if isinstance(connector, DuckDBConnector):
        return Dialect.DUCKDB
    if isinstance(connector, OracleConnector) and connector.query_enabled:
        return Dialect.ORACLE
    raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "grouping needs an enabled read-only source")


def bind_marker(dialect):
    return "$" if dialect == Dialect.DUCKDB else ":"


def time_predicate(dialect, field, column, binds):
    """Bounds are ISO UTC strings, inclusive at the start and exclusive at the end."""
    if dialect == Dialect.SQLITE:
        return (f"typeof({field}) = 'text' AND julianday({field}) >= julianday(:start) "
                f"AND julianday({field}) < julianday(:end)")
    if column.logical_type != "timestamptz":
        raise AppError(ErrorCode.INVALID_ARGS, "select a timezone-aware event timestamp column")
    if dialect == Dialect.DUCKDB:
        return f"{field} >= CAST($start AS TIMESTAMPTZ) AND {field} < CAST($end AS TIMESTAMPTZ)"
    for name in ("start", "end"):
        binds[name] = binds[name].replace("T", " ").replace("+00:00", " +00:00")
    fmt = "YYYY-MM-DD HH24:MI:SS TZH:TZM"
    return f"{field} >= TO_TIMESTAMP_TZ(:start, '{fmt}') AND {field} < TO_TIMESTAMP_TZ(:end, '{fmt}')"


def typed_projection(dialect, fields):
    """Keep the grouping engine's type/value pairs without Oracle-specific dynamic SQL."""
    if dialect != Dialect.ORACLE:
        return [item for field, _ in fields for item in (f"typeof({field})", field)]
    projections = []
    for field, column in fields:
        if column.logical_type == "string" and column.native_type.upper() not in {"CHAR", "VARCHAR2", "NCHAR", "NVARCHAR2"}:
            raise AppError(ErrorCode.INVALID_ARGS, "unsupported Oracle grouping column type")
        kind = "varchar" if column.logical_type == "string" else column.logical_type
        if kind not in {"varchar", "decimal", "integer", "float", "date", "timestamp", "timestamptz"}:
            raise AppError(ErrorCode.INVALID_ARGS, "unsupported Oracle grouping column type")
        if kind == "timestamptz":
            field = f"""TO_CHAR({field}, 'YYYY-MM-DD"T"HH24:MI:SS.FF6TZH:TZM')"""
        projections.extend((f"'{kind}'", field))
    return projections


def numeric_guard(dialect, field, column):
    if dialect == Dialect.SQLITE:
        return f"typeof({field}) IN ('integer', 'real')"
    if column.logical_type not in {"integer", "decimal", "float"}:
        raise AppError(ErrorCode.INVALID_ARGS, "numeric eligibility requires a numeric column")
    return None
