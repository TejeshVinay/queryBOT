"""Conservative AST checks before read-only database execution.

This is defense in depth; connector-level and database grants remain mandatory.
"""
from __future__ import annotations

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from app.connectors.errors import ConnectorError
from app.contracts.errors import ErrorCode

_BLOCKED_FUNCTIONS = frozenset({"load_extension", "readfile", "writefile", "read_csv", "read_parquet",
    "read_json", "read_blob", "read_text", "query", "query_table", "http_get", "http_post",
    "shell", "system", "exec", "execute", "sleep", "pg_read_file", "dblink"})


def validate_readonly(sql: str, dialect: str, allowed_tables: set[str]) -> None:
    try:
        statements = sqlglot.parse(sql, read=dialect)
    except Exception as exc:
        raise ConnectorError(ErrorCode.SQL_SYNTAX, "invalid query") from exc
    if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise ConnectorError(ErrorCode.SQL_POLICY, "query is not read-only")
    tree = statements[0]
    forbidden = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Command,
                 exp.Copy, exp.Attach, exp.Pragma, exp.Into)
    if any(isinstance(node, forbidden) for node in tree.walk()):
        raise ConnectorError(ErrorCode.SQL_POLICY, "query is not read-only")
    for function in tree.find_all(exp.Func):
        name = function.name if isinstance(function, exp.Anonymous) else function.sql_name()
        if name.lower() in _BLOCKED_FUNCTIONS:
            raise ConnectorError(ErrorCode.SQL_POLICY, "function is not permitted")
    allowed = {name.casefold() for name in allowed_tables}
    for scope in traverse_scope(tree):
        for table in scope.tables:
            if not isinstance(table.this, exp.Identifier):
                raise ConnectorError(ErrorCode.SQL_POLICY, "table function is not permitted")
            if not table.db and not table.catalog and table.name in scope.cte_sources:
                continue
            qualified = ".".join(part for part in (table.catalog, table.db, table.name) if part)
            if qualified.casefold() not in allowed:
                raise ConnectorError(ErrorCode.SQL_POLICY, "table is not permitted")
