"""DuckDB connector backed by a one-shot subprocess."""
from __future__ import annotations

from pathlib import Path
from uuid import UUID, uuid4

from app.connectors.base import ColumnMeta, Dialect, ForeignKeyMeta, ObjectMeta, ProbeResult, QueryRequest, QueryResult
from app.connectors.duckdb_worker.runner import DuckDBJobRunner
from app.connectors.errors import ConnectorError
from app.connectors.types import normalize_identifier
from app.contracts.errors import ErrorCode


def logical_type(native: str) -> str:
    native = native.upper()
    if ("TIMESTAMP" in native and "WITH TIME ZONE" in native) or "TIMESTAMPTZ" in native:
        return "timestamptz"
    if "TIMESTAMP" in native:
        return "timestamp"
    if native == "DATE":
        return "date"
    if "INT" in native:
        return "integer"
    if "DECIMAL" in native or "NUMERIC" in native or native == "NUMBER":
        return "decimal"
    if native in ("FLOAT", "DOUBLE", "REAL"):
        return "float"
    if native in ("BOOL", "BOOLEAN"):
        return "boolean"
    return "string"


def columns_from_pairs(pairs):
    used: set[str] = set()
    result = []
    for ordinal, (name, native, nullable) in enumerate(pairs):
        base = normalize_identifier(name, ordinal)
        canonical = base
        suffix = 1
        while canonical in used:
            canonical = f"{base}_{suffix}"
            suffix += 1
        used.add(canonical)
        result.append(ColumnMeta(name, canonical, logical_type(native), native, nullable, ordinal))
    return tuple(result)


class DuckDBConnector:
    def __init__(self, path: Path, *, runner: DuckDBJobRunner | None = None,
                 memory_limit: str = "512MB", threads: int = 2):
        self._path = str(path.resolve())
        self._runner = runner or DuckDBJobRunner()
        self._limits = {"memory_limit": memory_limit, "threads": threads}

    def _run(self, execution_id, request, deadline, *, cancelled=None):
        return self._runner.run(execution_id, {**request, **self._limits, "path": self._path}, deadline,
                                cancelled=cancelled)

    def probe(self, deadline: float) -> ProbeResult:
        self._run(uuid4(), {"op": "probe"}, deadline)
        return ProbeResult(True, Dialect.DUCKDB)

    def discover(self, deadline: float) -> tuple[ObjectMeta, ...]:
        result = self._run(uuid4(), {"op": "discover"}, deadline)
        grouped: dict[tuple[str, str], list] = {}
        kinds = {}
        primary_keys = {}
        foreign_keys: dict[tuple[str, str], list[ForeignKeyMeta]] = {}
        for schema, table, name, native, nullable, kind in result["columns"]:
            key = (schema, table)
            grouped.setdefault(key, []).append((name, native, nullable == "YES"))
            kinds[key] = "view" if kind == "VIEW" else "table"
        for schema, table, kind, name, cols, target, target_cols in result["keys"]:
            key = (schema, table)
            if kind == "PRIMARY KEY":
                primary_keys[key] = tuple(cols)
            else:
                foreign_keys.setdefault(key, []).append(
                    ForeignKeyMeta(tuple(cols), target, tuple(target_cols), name, schema)
                )
        return tuple(ObjectMeta(name=key[1], schema=key[0], kind=kinds[key],
                                columns=columns_from_pairs(columns), primary_key=primary_keys.get(key, ()),
                                foreign_keys=tuple(foreign_keys.get(key, ())))
                     for key, columns in grouped.items())

    def execute_readonly(self, request: QueryRequest, *, cancelled=None, explain=False) -> QueryResult:
        if request.max_rows < 1 or request.max_bytes < 1:
            raise ConnectorError(ErrorCode.INVALID_ARGS, "invalid query limits")
        result = self._run(request.execution_id, {
            "op": "explain" if explain else "execute", "sql": request.sql,
            "binds": dict(request.binds), "max_rows": request.max_rows, "max_bytes": request.max_bytes,
            "fetch_rows": request.fetch_rows,
        }, request.deadline, cancelled=cancelled)
        rows = tuple(tuple(row) for row in result["rows"])
        reason = result["reason"]
        return QueryResult(columns=columns_from_pairs((name, native, True) for name, native in result["columns"]),
                           rows=rows, saved_row_count=len(rows), saved_byte_count=result["size"],
                           more_rows_detected=reason is not None, truncated=reason is not None,
                           truncation_reason=reason,
                           more_rows_status="truncated_more_rows" if reason else "exact_complete",
                           duration_ms=result["duration_ms"])

    def cancel(self, execution_id: UUID) -> None:
        self._runner.cancel(execution_id)

    def close(self) -> None:
        self._runner.cancel_all()
