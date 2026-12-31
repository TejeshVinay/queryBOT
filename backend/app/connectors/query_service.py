"""Execute authorized local fixture queries through the selected dialect policy."""
from __future__ import annotations

import time
from dataclasses import replace
from threading import Event
from uuid import UUID

from sqlalchemy.orm import Session

from app.connectors.base import ObjectMeta, QueryRequest, QueryResult
from app.connectors.duckdb import DuckDBConnector
from app.connectors.oracle import OracleConnector
from app.connectors.registry import ConnectorRegistry
from app.connectors.sql_policy import validate_readonly
from app.connectors.sqlite import SQLiteConnector, sqlite_identifier
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope


def query_result_payload(result: QueryResult, binds: dict) -> dict:
    return {"columns": [column.name for column in result.columns], "rows": result.rows,
            "truncated": result.truncated, "truncation_reason": result.truncation_reason,
            "row_count": result.saved_row_count, "parameters": binds,
            "materialized_row_count": result.saved_row_count,
            "total_matching_rows": None if result.truncated else result.saved_row_count,
            "count_status": result.more_rows_status,
            "count_scope": "query_output_after_sql_limits",
            "status": "success",
            "saved_bytes": result.saved_byte_count, "duration_ms": result.duration_ms}


def restrict_catalog(objects: tuple[ObjectMeta, ...],
                     policy: dict[str, list[str]] | None) -> tuple[ObjectMeta, ...]:
    if policy is None:
        return objects
    allowed = {sqlite_identifier(table): {sqlite_identifier(col) for col in cols}
               for table, cols in policy.items()}
    result = []
    for obj in objects:
        columns = allowed.get(sqlite_identifier(obj.name), set())
        permitted = tuple(col for col in obj.columns if sqlite_identifier(col.name) in columns)
        if obj.kind != "table" or not permitted:
            continue
        keys = tuple(key for key in obj.foreign_keys
                     if key.target_schema in (None, "main") and key.target_columns
                     and all(sqlite_identifier(col) in columns for col in key.columns)
                     and all(sqlite_identifier(col) in allowed.get(sqlite_identifier(key.target_object), set())
                             for col in key.target_columns))
        primary = obj.primary_key if all(sqlite_identifier(col) in columns for col in obj.primary_key) else ()
        result.append(replace(obj, columns=permitted, primary_key=primary, foreign_keys=keys))
    return tuple(result)


def validate_scoped_sql(registry, scope, session, source_id, sql, deadline):
    """Validate the static read-only policy against authorized objects without executing SQL."""
    resolved = registry.resolve(scope, source_id, session)
    connector = resolved.connector
    try:
        metadata = restrict_catalog(connector.discover(deadline), resolved.source.column_policy)
        if isinstance(connector, SQLiteConnector):
            validate_readonly(sql, "sqlite", {sqlite_identifier(obj.name) for obj in metadata if obj.kind == "table"})
        elif isinstance(connector, DuckDBConnector) and resolved.source.column_policy is None:
            tables = {f"{obj.schema}.{obj.name}" for obj in metadata if obj.kind == "table" and obj.schema}
            tables.update(obj.name for obj in metadata if obj.kind == "table" and obj.schema == "main")
            validate_readonly(sql, "duckdb", tables)
        elif isinstance(connector, OracleConnector) and connector.query_enabled and resolved.source.column_policy is None:
            connector.validate_sql(sql, {(obj.schema, obj.name) for obj in metadata if obj.schema and obj.kind in {"table", "view"}})
        else:
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "query execution unavailable")
        session.expire_all()
        current = registry.resolve(scope, source_id, session, expected_grant_epoch=resolved.grant_epoch)
        current.connector.close()
        return current.grant_epoch
    finally:
        connector.close()


def execute_scoped_query(registry: ConnectorRegistry, scope: RequestScope, session: Session,
                         source_id: UUID, request: QueryRequest, *,
                         allowed_columns: dict[str, set[str]] | None = None,
                         expected_grant_epoch: int, cancelled: Event | None = None,
                         grouping_population: bool = False, analytical_population: bool = False,
                         explain: bool = False) -> QueryResult:
    """Apply persisted policy. An internal caller may further narrow it."""
    settings = registry.settings
    if request.max_rows < 1 or request.max_bytes < 1:
        raise AppError(ErrorCode.INVALID_ARGS, "invalid query limits")
    row_cap = settings.import_max_rows if grouping_population or analytical_population else settings.result_max_rows
    requested_batch = min(1000, settings.duckdb_chunk_rows, max(1, (64 * 1024 * 1024) // request.max_bytes))
    request = replace(request, max_rows=min(request.max_rows, row_cap),
                      max_bytes=min(request.max_bytes, settings.result_max_bytes),
                      fetch_rows=max(1, requested_batch) if grouping_population or analytical_population else 1,
                      deadline=min(request.deadline, time.monotonic() + settings.query_timeout_seconds))
    resolved = registry.resolve(scope, source_id, session, expected_grant_epoch=expected_grant_epoch)
    connector = resolved.connector
    try:
        if not isinstance(connector, (SQLiteConnector, DuckDBConnector, OracleConnector)):
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "scoped query execution unavailable")
        if isinstance(connector, OracleConnector) and not connector.query_enabled:
            raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Oracle fixture query execution is disabled")
        metadata = restrict_catalog(connector.discover(request.deadline), resolved.source.column_policy)
        if isinstance(connector, SQLiteConnector):
            catalog = {sqlite_identifier(obj.name): {sqlite_identifier(column.name) for column in obj.columns}
                       for obj in metadata if obj.kind == "table" and obj.columns}
            if allowed_columns is not None:
                for table, columns in allowed_columns.items():
                    if not columns or not {sqlite_identifier(name) for name in columns}.issubset(catalog.get(sqlite_identifier(table), set())):
                        raise AppError(ErrorCode.FORBIDDEN, "query policy does not match catalog")
                catalog = allowed_columns
            validate_readonly(request.sql, "sqlite", set(catalog))
            if explain:
                request = replace(request, sql="EXPLAIN QUERY PLAN " + request.sql)
            result = connector.execute_scoped(request, catalog, cancelled=cancelled)
        elif isinstance(connector, DuckDBConnector):
            # The registry admits read-only local fixtures and app-authored databases.
            # DuckDB lacks SQLite's engine authorizer, so reject column policies here.
            if allowed_columns is not None or resolved.source.column_policy is not None:
                raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "DuckDB column restrictions are unavailable")
            tables = {f"{obj.schema}.{obj.name}" for obj in metadata if obj.kind == "table" and obj.schema}
            tables.update(obj.name for obj in metadata if obj.kind == "table" and obj.schema == "main")
            validate_readonly(request.sql, "duckdb", tables)
            result = connector.execute_readonly(request, cancelled=cancelled, explain=explain)
        else:
            if explain:
                raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "read-only Oracle execution plans are unavailable")
            if allowed_columns is not None or resolved.source.column_policy is not None:
                raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "Oracle fixture column restrictions are unavailable")
            tables = {(obj.schema, obj.name) for obj in metadata if obj.schema and obj.kind in {"table", "view"}}
            result = connector.execute_readonly(request, allowed_objects=tables, cancelled=cancelled)
        if cancelled is not None and cancelled.is_set():
            raise AppError(ErrorCode.CANCELLED, "query cancelled")
        # A grant may be revoked while a long query is running; do not return its
        # results without rechecking the live authorization and epoch.
        session.expire_all()
        rechecked = registry.resolve(scope, source_id, session, expected_grant_epoch=expected_grant_epoch)
        rechecked.connector.close()
        return result
    finally:
        connector.close()
