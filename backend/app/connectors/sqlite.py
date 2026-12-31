"""Read-only SQLite connector. Source authorization is enforced by the registry."""
from __future__ import annotations

import re
import sqlite3
import threading
import time
from string import ascii_lowercase, ascii_uppercase
from pathlib import Path
from uuid import UUID

from app.connectors.base import ForeignKeyMeta, ObjectMeta, ProbeResult, Dialect, QueryRequest, QueryResult
from app.connectors.duckdb import columns_from_pairs
from app.connectors.errors import ConnectorError
from app.connectors.types import encode_cell, measure_row_bytes
from app.contracts.errors import ErrorCode

_ASCII_FOLD = str.maketrans(ascii_uppercase, ascii_lowercase)
_ANALYTICAL_FUNCTIONS = frozenset("""
abs avg ceil ceiling char coalesce concat concat_ws count cume_dist date datetime
dense_rank exp first_value floor format glob group_concat hex if ifnull iif instr
julianday lag last_value lead length like likelihood likely ln log log10 log2
lower ltrim max min mod nth_value ntile nullif percent_rank pow power printf
rank replace round row_number rtrim sign sqrt strftime string_agg substr substring
sum time timediff total trim trunc typeof unicode unixepoch unlikely upper
""".split())


def sqlite_identifier(name: str) -> str:
    return name.translate(_ASCII_FOLD)


class SQLiteConnector:
    def __init__(self, path: Path):
        self._uri = path.resolve().as_uri() + "?mode=ro"
        self._lock = threading.Lock()
        self._active: dict[UUID, sqlite3.Connection] = {}
        self._cancelled: set[UUID] = set()

    def _connect(self, deadline: float) -> sqlite3.Connection:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ConnectorError(ErrorCode.SQL_TIMEOUT, "query timed out")
        try:
            connection = sqlite3.connect(self._uri, uri=True, timeout=remaining, check_same_thread=False)
            connection.execute("PRAGMA query_only=ON")
            connection.execute("PRAGMA trusted_schema=OFF")
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            return connection
        except sqlite3.Error as exc:
            raise ConnectorError(ErrorCode.SOURCE_UNAVAILABLE, "datasource unavailable") from exc

    def probe(self, deadline: float) -> ProbeResult:
        connection = self._connect(deadline)
        try:
            connection.execute("SELECT 1").fetchone()
            return ProbeResult(True, Dialect.SQLITE)
        finally:
            connection.close()

    def discover(self, deadline: float) -> tuple[ObjectMeta, ...]:
        connection = self._connect(deadline)
        try:
            objects = connection.execute("SELECT name, type FROM sqlite_schema "
                                         "WHERE type IN ('table', 'view') AND substr(name, 1, 7) <> 'sqlite_' "
                                         "ORDER BY name").fetchall()
            result = []
            for name, kind in objects:
                if time.monotonic() >= deadline:
                    raise ConnectorError(ErrorCode.SQL_TIMEOUT, "discovery timed out")
                rows = connection.execute("SELECT name, type, [notnull], pk FROM pragma_table_info(?) ORDER BY cid", (name,)).fetchall()
                columns = columns_from_pairs((col, native or "", not bool(notnull)) for col, native, notnull, _ in rows)
                pk = tuple(row[0] for row in sorted((r for r in rows if r[3]), key=lambda r: r[3]))
                fk_rows = connection.execute('SELECT id, seq, "table", "from", "to" FROM pragma_foreign_key_list(?) ORDER BY id, seq', (name,)).fetchall()
                groups: dict[int, list] = {}
                for row in fk_rows:
                    groups.setdefault(row[0], []).append(row)
                fks = tuple(ForeignKeyMeta(tuple(r[3] for r in group), group[0][2],
                                           tuple(r[4] or "" for r in group)) for group in groups.values())
                result.append(ObjectMeta(name, None, kind, columns, pk, fks))
            return tuple(result)
        except sqlite3.Error as exc:
            code = ErrorCode.SQL_TIMEOUT if time.monotonic() >= deadline else ErrorCode.SOURCE_UNAVAILABLE
            raise ConnectorError(code, "discovery failed") from exc
        finally:
            connection.close()

    def execute_readonly(self, request: QueryRequest) -> QueryResult:
        return self._execute(request, None)

    def execute_scoped(self, request: QueryRequest, allowed_columns: dict[str, set[str]],
                       *, cancelled: threading.Event | None = None) -> QueryResult:
        """Apply a trusted catalog-derived table/column allowlist at SQLite's authorizer."""
        normalized = {sqlite_identifier(table): {sqlite_identifier(column) for column in columns}
                      for table, columns in allowed_columns.items()}
        return self._execute(request, normalized, cancelled=cancelled)

    def _execute(self, request: QueryRequest, allowed_columns: dict[str, set[str]] | None,
                 *, cancelled: threading.Event | None = None) -> QueryResult:
        if request.max_rows < 1 or request.max_bytes < 1 or not 1 <= request.fetch_rows <= 1000:
            raise ConnectorError(ErrorCode.INVALID_ARGS, "invalid query limits")
        if cancelled is not None and cancelled.is_set():
            raise ConnectorError(ErrorCode.CANCELLED, "query cancelled")
        start = time.monotonic()
        connection = self._connect(request.deadline)
        connection.set_progress_handler(
            lambda: int(time.monotonic() >= request.deadline or (cancelled is not None and cancelled.is_set())), 1000)
        # Bound oversized SQLite strings/blobs before a single cell can be materialized.
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, max(1_048_576, min(request.max_bytes + 65_536, 11_000_000)))
        with self._lock:
            if request.execution_id in self._active:
                connection.close()
                raise ConnectorError(ErrorCode.CONFLICT, "execution already active")
            self._active[request.execution_id] = connection
        try:
            allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}
            def authorize(action, arg1, arg2, db, source):
                if action == sqlite3.SQLITE_FUNCTION:
                    name = (arg2 or "").lower()
                    if name == "load_extension" or (allowed_columns is not None and name not in _ANALYTICAL_FUNCTIONS):
                        return sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_READ and db not in ("main", None):
                    return sqlite3.SQLITE_DENY
                if action == sqlite3.SQLITE_READ and allowed_columns is not None:
                    columns = allowed_columns.get(sqlite_identifier(arg1 or ""))
                    if columns is None or (arg2 and sqlite_identifier(arg2) not in columns):
                        return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY
            connection.set_authorizer(authorize)
            cursor = connection.execute(request.sql, request.binds)
            if cursor.description is None:
                raise ConnectorError(ErrorCode.SQL_POLICY, "query must return rows")
            columns = columns_from_pairs((col[0], "", True) for col in cursor.description)
            rows, size, reason = [], 0, None
            while reason is None and (batch := cursor.fetchmany(min(request.fetch_rows, request.max_rows - len(rows) + 1))):
                for row in batch:
                    if len(rows) >= request.max_rows:
                        reason = "row_cap"
                        break
                    encoded = tuple(encode_cell(value, "string") for value in row)
                    row_size = measure_row_bytes(encoded)
                    if size + row_size > request.max_bytes:
                        reason = "byte_cap"
                        break
                    rows.append(encoded)
                    size += row_size
            return QueryResult(columns, tuple(rows), len(rows), size, reason is not None,
                               reason is not None, reason,
                               "truncated_more_rows" if reason else "exact_complete",
                               int((time.monotonic() - start) * 1000))
        except sqlite3.Error as exc:
            with self._lock:
                interrupted = request.execution_id in self._cancelled
            interrupted = interrupted or (cancelled is not None and cancelled.is_set())
            if interrupted:
                code = ErrorCode.CANCELLED
            elif time.monotonic() >= request.deadline:
                code = ErrorCode.SQL_TIMEOUT
            elif (getattr(exc, "sqlite_errorcode", None) == sqlite3.SQLITE_ERROR
                  and any(text in str(exc).lower() for text in ("syntax error", "no such column", "no such table"))):
                code = ErrorCode.SQL_SYNTAX
            else:
                code = ErrorCode.SQL_POLICY
            hint = "query failed"
            if code == ErrorCode.SQL_SYNTAX:
                match = re.fullmatch(r"(no such column|no such table): ([\w.]+)", str(exc))
                hint = match[0][:200] if match else "Check SQL syntax, table names and column references."
            raise ConnectorError(code, hint) from exc
        finally:
            with self._lock:
                self._active.pop(request.execution_id, None)
                self._cancelled.discard(request.execution_id)
            connection.close()

    def cancel(self, execution_id: UUID) -> None:
        with self._lock:
            if connection := self._active.get(execution_id):
                self._cancelled.add(execution_id)
                connection.interrupt()

    def close(self) -> None:
        with self._lock:
            for execution_id, connection in self._active.items():
                self._cancelled.add(execution_id)
                connection.interrupt()
