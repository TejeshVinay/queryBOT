"""Oracle fixture connector with read-only SQL policy and bounded fetching."""
from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Mapping
from uuid import UUID

import oracledb
import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from app.connectors.base import Dialect, ForeignKeyMeta, ObjectMeta, ProbeResult, QueryRequest, QueryResult
from app.connectors.duckdb import columns_from_pairs
from app.connectors.errors import ConnectorError, map_oracle_error
from app.connectors.types import encode_cell, measure_row_bytes
from app.contracts.errors import ErrorCode

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_$#]*$")
_TIMEZONE = re.compile(r"^[A-Za-z0-9_/+:-]+$")
_ENVIRONMENT_KEY = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_SAFE_FUNCTIONS = frozenset((
    "ABS", "AVG", "CASE", "CAST", "CEIL", "COALESCE", "CONCAT", "COUNT", "CURRENT_DATE",
    "CURRENT_TIMESTAMP", "DATE_TRUNC", "DENSE_RANK", "EXTRACT", "FLOOR", "GROUP_CONCAT", "IF",
    "LAG", "LEAD", "LENGTH", "LOWER", "LTRIM", "MAX", "MIN", "MOD", "NULLIF", "RANK", "REPLACE", "ROUND", "ROW_NUMBER",
    "RTRIM", "STDDEV", "SUBSTRING", "SUM", "TO_CHAR", "TO_DATE", "TO_NUMBER", "TO_TIMESTAMP",
    "TO_TIMESTAMP_TZ", "TRIM", "UPPER", "VARIANCE",
))


@dataclass(frozen=True)
class OracleConfig:
    dsn: str
    user: str
    password_env: str
    allowed_schemas: tuple[str, ...]
    current_schema: str | None = None
    session_timezone: str = "UTC"
    query_enabled: bool = False

    def __post_init__(self):
        if (not self.dsn or not self.user or not _ENVIRONMENT_KEY.fullmatch(self.password_env) or not self.allowed_schemas
            or any(not _IDENTIFIER.fullmatch(s) for s in self.allowed_schemas)
            or (self.current_schema and not _IDENTIFIER.fullmatch(self.current_schema))
            or (self.current_schema and self.current_schema.upper() not in {s.upper() for s in self.allowed_schemas})
            or not _TIMEZONE.fullmatch(self.session_timezone)):
            raise ValueError("invalid Oracle configuration")

    @classmethod
    def from_settings(cls, fields, *, allowed_schemas, query_enabled):
        fields = dict(fields)
        listener = {name: fields.pop(name) for name in ("host", "port", "protocol", "service_name", "sid")
                    if name in fields}
        if listener:
            host = listener.get("host")
            port = listener.get("port", 1521)
            service = listener.get("service_name")
            sid = listener.get("sid")
            protocol = listener.get("protocol", "tcps")
            if ("dsn" in fields or not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9.:-]+", host)
                    or type(port) is not int or not 1 <= port <= 65_535 or protocol not in {"tcp", "tcps"}
                    or (service is None) == (sid is None)
                    or not isinstance(service or sid, str) or not re.fullmatch(r"[A-Za-z0-9_.\-]+", service or sid)):
                raise ValueError("invalid Oracle listener configuration")
            fields["dsn"] = oracledb.ConnectParams(host=host, port=port, protocol=protocol,
                                                   service_name=service, sid=sid).get_connect_string()
        if any(not isinstance(value, str) for value in fields.values()):
            raise ValueError("invalid Oracle configuration")
        return cls(**fields, allowed_schemas=allowed_schemas, query_enabled=query_enabled)


def _deadline(connection: Any, deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise ConnectorError(ErrorCode.SQL_TIMEOUT, "query timed out")
    connection.call_timeout = max(1, int(remaining * 1000))


def _oracle_name(identifier) -> str:
    return identifier.name if identifier.args.get("quoted") else identifier.name.upper()


def _validate(sql: str, config: OracleConfig, allowed_objects: set[tuple[str, str]] | None = None) -> None:
    try:
        statements = sqlglot.parse(sql, read="oracle")
    except Exception as exc:
        raise ConnectorError(ErrorCode.SQL_SYNTAX, "invalid query") from exc
    if (len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.Union, exp.Intersect, exp.Except))
        or any(isinstance(node, (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Command, exp.Into,
                                 exp.Lock, exp.Dot, exp.Hint))
               for node in statements[0].walk())):
        raise ConnectorError(ErrorCode.SQL_POLICY, "query is not read-only")
    tree = statements[0]
    for expression in tree.find_all(exp.Func):
        # SQLGlot also represents boolean connectives as Func nodes.
        if isinstance(expression, (exp.And, exp.Or)):
            continue
        name = expression.name.upper() if isinstance(expression, exp.Anonymous) else expression.sql_name()
        if name not in _SAFE_FUNCTIONS:
            raise ConnectorError(ErrorCode.SQL_POLICY, "function is not permitted")
    if any(column.name.upper() in {"NEXTVAL", "CURRVAL"} for column in tree.find_all(exp.Column)):
        raise ConnectorError(ErrorCode.SQL_POLICY, "sequence expressions are not permitted")
    schemas = {schema.upper() for schema in config.allowed_schemas}
    default = config.current_schema.upper() if config.current_schema else None
    for scope in traverse_scope(tree):
        for table in scope.tables:
            owner = table.args.get("db")
            if not isinstance(table.this, exp.Identifier) or table.catalog or (owner and not isinstance(owner, exp.Identifier)):
                raise ConnectorError(ErrorCode.SQL_POLICY, "table expression is not permitted")
            name = _oracle_name(table.this)
            if not owner and table.name in scope.cte_sources:
                continue
            schema = _oracle_name(owner) if owner else default
            if ("@" in name or schema not in schemas
                    or (allowed_objects is not None and (schema, name) not in allowed_objects)):
                raise ConnectorError(ErrorCode.SQL_POLICY, "table is not permitted")


class OracleConnector:
    def __init__(self, config: OracleConfig, *, driver=oracledb, environ: Mapping[str, str] | None = None):
        self._config = config
        self._driver = driver
        self._environ = os.environ if environ is None else environ
        self._lock = threading.Lock()
        self._active: dict[UUID, Any] = {}
        self._cancelled: set[UUID] = set()

    @property
    def query_enabled(self):
        return self._config.query_enabled

    def _connect(self, deadline: float):
        password = self._environ.get(self._config.password_env)
        if not password:
            raise ConnectorError(ErrorCode.SOURCE_UNAVAILABLE, "oracle credentials unavailable")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ConnectorError(ErrorCode.SQL_TIMEOUT, "query timed out")
        try:
            conn = self._driver.connect(user=self._config.user, password=password, dsn=self._config.dsn,
                                        tcp_connect_timeout=min(remaining, 5), retry_count=0)
            try:
                _deadline(conn, deadline)
            except BaseException:
                conn.close()
                raise
            return conn
        except ConnectorError:
            raise
        except Exception as exc:
            raise map_oracle_error(exc) from exc

    def _prepare(self, connection, cursor, deadline):
        if self._config.current_schema:
            _deadline(connection, deadline)
            cursor.execute(f"ALTER SESSION SET CURRENT_SCHEMA = {self._config.current_schema}")
        _deadline(connection, deadline)
        cursor.execute(f"ALTER SESSION SET TIME_ZONE = '{self._config.session_timezone}'")
        _deadline(connection, deadline)
        cursor.execute("SET TRANSACTION READ ONLY")

    def probe(self, deadline: float) -> ProbeResult:
        conn = self._connect(deadline)
        try:
            cursor = conn.cursor()
            try:
                _deadline(conn, deadline)
                cursor.execute("SELECT 1 FROM DUAL")
                cursor.fetchone()
                return ProbeResult(True, Dialect.ORACLE)
            finally:
                cursor.close()
        except ConnectorError:
            raise
        except Exception as exc:
            raise map_oracle_error(exc) from exc
        finally:
            conn.close()

    def discover(self, deadline: float) -> tuple[ObjectMeta, ...]:
        conn = self._connect(deadline)
        try:
            cursor = conn.cursor()
            try:
                self._prepare(conn, cursor, deadline)
                binds = {f"owner_{i}": name.upper() for i, name in enumerate(self._config.allowed_schemas)}
                placeholders = ", ".join(":" + name for name in binds)
                _deadline(conn, deadline)
                cursor.execute("SELECT owner, table_name, column_name, data_type, nullable, column_id "
                               "FROM all_tab_columns WHERE owner IN (" + placeholders + ") "
                               "ORDER BY owner, table_name, column_id", binds)
                grouped: dict[tuple[str, str], list] = {}
                while True:
                    _deadline(conn, deadline)
                    row = cursor.fetchone()
                    if row is None:
                        break
                    owner, table, name, native, nullable, _ = row
                    grouped.setdefault((owner, table), []).append((name, native, nullable == "Y"))
                _deadline(conn, deadline)
                cursor.execute("""SELECT c.owner, c.table_name, c.constraint_type, c.constraint_name,
                    col.column_name, target.owner, target.table_name, target_col.column_name
                    FROM all_constraints c
                    JOIN all_cons_columns col ON col.owner = c.owner AND col.constraint_name = c.constraint_name
                    LEFT JOIN all_constraints target
                      ON target.owner = c.r_owner AND target.constraint_name = c.r_constraint_name
                    LEFT JOIN all_cons_columns target_col
                      ON target_col.owner = target.owner AND target_col.constraint_name = target.constraint_name
                      AND target_col.position = col.position
                    WHERE c.owner IN (""" + placeholders + """)
                      AND c.constraint_type IN ('P', 'R') AND c.status = 'ENABLED'
                      AND c.validated = 'VALIDATED'
                    ORDER BY c.owner, c.table_name, c.constraint_name, col.position""", binds)
                keys: dict[tuple[str, str, str, str], list[tuple]] = {}
                while True:
                    _deadline(conn, deadline)
                    row = cursor.fetchone()
                    if row is None:
                        break
                    owner, table, kind, name, *fields = row
                    keys.setdefault((owner, table, kind, name), []).append(tuple(fields))
                primary_keys = {}
                foreign_keys: dict[tuple[str, str], list[ForeignKeyMeta]] = {}
                for (owner, table, kind, name), fields in keys.items():
                    key = (owner, table)
                    columns = tuple(field[0] for field in fields)
                    if kind == "P":
                        primary_keys[key] = columns
                    elif (fields[0][1], fields[0][2]) in grouped and all(field[3] is not None for field in fields):
                        foreign_keys.setdefault(key, []).append(ForeignKeyMeta(
                            columns, fields[0][2], tuple(field[3] for field in fields), name, fields[0][1]))
                return tuple(ObjectMeta(table, owner, "table", columns_from_pairs(columns),
                    primary_keys.get((owner, table), ()), tuple(foreign_keys.get((owner, table), ())))
                    for (owner, table), columns in grouped.items())
            finally:
                cursor.close()
        except ConnectorError:
            raise
        except Exception as exc:
            raise map_oracle_error(exc) from exc
        finally:
            conn.close()

    def validate_sql(self, sql, allowed_objects):
        _validate(sql, self._config, allowed_objects)

    def execute_readonly(self, request: QueryRequest, *, allowed_objects=None, cancelled=None) -> QueryResult:
        if request.max_rows < 1 or request.max_bytes < 1:
            raise ConnectorError(ErrorCode.INVALID_ARGS, "invalid query limits")
        _validate(request.sql, self._config, allowed_objects)
        if cancelled is not None and cancelled.is_set():
            raise ConnectorError(ErrorCode.CANCELLED, "query cancelled")
        start = time.monotonic()
        conn = self._connect(request.deadline)
        with self._lock:
            if request.execution_id in self._active:
                conn.close()
                raise ConnectorError(ErrorCode.CONFLICT, "execution already active")
            self._active[request.execution_id] = conn
        finished = threading.Event()

        def check_cancelled():
            while not finished.wait(0.1):
                if cancelled.is_set():
                    self.cancel(request.execution_id)
                    return

        watcher = threading.Thread(target=check_cancelled, daemon=True) if cancelled is not None else None
        try:
            if watcher is not None:
                watcher.start()
            cursor = conn.cursor()
            try:
                cursor.arraysize = min(50, request.max_rows + 1)
                cursor.prefetchrows = 0
                self._prepare(conn, cursor, request.deadline)
                _deadline(conn, request.deadline)
                cursor.execute(request.sql, dict(request.binds), fetch_decimals=True, fetch_lobs=True)
                columns = columns_from_pairs((col[0], getattr(col[1], "name", str(col[1])).removeprefix("DB_TYPE_"),
                                              getattr(col, "null_ok", True)) for col in cursor.description)
                rows, size, reason = [], 0, None
                while True:
                    if cancelled is not None and cancelled.is_set():
                        raise ConnectorError(ErrorCode.CANCELLED, "query cancelled")
                    _deadline(conn, request.deadline)
                    row = cursor.fetchone()
                    if row is None:
                        break
                    if len(rows) >= request.max_rows:
                        reason = "row_cap"
                        break
                    encoded = tuple(encode_cell(value, columns[i].logical_type) for i, value in enumerate(row))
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
            finally:
                cursor.close()
        except ConnectorError:
            raise
        except Exception as exc:
            with self._lock:
                cancelled = request.execution_id in self._cancelled
            if cancelled:
                raise ConnectorError(ErrorCode.CANCELLED, "query cancelled") from exc
            raise map_oracle_error(exc) from exc
        finally:
            finished.set()
            with self._lock:
                self._active.pop(request.execution_id, None)
                self._cancelled.discard(request.execution_id)
            if watcher is not None:
                watcher.join(timeout=0.5)
            conn.close()

    def cancel(self, execution_id: UUID) -> None:
        with self._lock:
            if conn := self._active.get(execution_id):
                self._cancelled.add(execution_id)
                conn.cancel()

    def close(self) -> None:
        with self._lock:
            for execution_id, conn in self._active.items():
                self._cancelled.add(execution_id)
                conn.cancel()
