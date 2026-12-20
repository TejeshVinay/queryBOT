"""Internal, bounded SQLite reads; not a datasource authorization boundary."""

from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class QueryPreview:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    truncated: bool


class SQLiteReadOnly:
    """Execute a single SQLite query against an existing database in read-only mode.

    Callers must authorize the datasource separately. This internal component is
    not exposed to users or models directly.
    """

    def __init__(self, path: Path):
        self._uri = path.resolve().as_uri() + '?mode=ro'

    def query(self, sql: str, *, max_rows: int = 1000, timeout_seconds: float = 5) -> QueryPreview:
        if not 1 <= max_rows <= 10000 or timeout_seconds <= 0:
            raise ValueError('invalid query limits')
        deadline = time.monotonic() + timeout_seconds
        connection = sqlite3.connect(self._uri, uri=True, timeout=timeout_seconds)
        try:
            connection.execute('PRAGMA query_only=ON')
            allowed = {sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ, sqlite3.SQLITE_FUNCTION, sqlite3.SQLITE_RECURSIVE}

            def authorize(action: int, arg1: str | None, arg2: str | None, db: str | None, source: str | None) -> int:
                if action == sqlite3.SQLITE_FUNCTION and (arg2 or '').lower() == 'load_extension':
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK if action in allowed else sqlite3.SQLITE_DENY

            connection.set_authorizer(authorize)
            connection.set_progress_handler(lambda: int(time.monotonic() >= deadline), 1000)
            cursor = connection.execute(sql)
            if cursor.description is None:
                raise sqlite3.OperationalError('query did not return results')
            rows = cursor.fetchmany(max_rows + 1)
            return QueryPreview([column[0] for column in cursor.description], rows[:max_rows], len(rows) > max_rows)
        finally:
            connection.close()
