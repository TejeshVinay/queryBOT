"""Execute one bounded, read-only DuckDB operation in a fresh interpreter.

This subprocess is defense in depth, not an operating-system sandbox.
"""
from __future__ import annotations

import datetime
import decimal
import json
import re
import sys
import time

import duckdb
import sqlglot
from sqlglot import exp


class PolicyError(Exception):
    pass


def validate_sql(sql: str) -> None:
    try:
        statements = sqlglot.parse(sql, read="duckdb")
    except Exception as exc:
        raise PolicyError("SQL_SYNTAX") from exc
    if len(statements) != 1 or not isinstance(statements[0], (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise PolicyError("SQL_POLICY")
    tree = statements[0]
    forbidden = (exp.Insert, exp.Update, exp.Delete, exp.Create, exp.Drop, exp.Command,
                 exp.Copy, exp.Attach, exp.Pragma, exp.Into)
    if any(isinstance(node, forbidden) for node in tree.walk()):
        raise PolicyError("SQL_POLICY")
    # Reject all table-valued functions, including indirect filesystem/network readers.
    if any(not isinstance(table.this, exp.Identifier) for table in tree.find_all(exp.Table)):
        raise PolicyError("SQL_POLICY")
    for fn in tree.find_all(exp.Func):
        name = fn.name if isinstance(fn, exp.Anonymous) else fn.sql_name()
        if name.lower() in {"query", "query_table", "getvariable", "setvariable"}:
            raise PolicyError("SQL_POLICY")


def encode(value):
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return str(value) if abs(value) > 9007199254740991 else value
    if isinstance(value, decimal.Decimal):
        return str(value)
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, float):
        if not (-float("inf") < value < float("inf")):
            raise PolicyError("INVALID_ARGS")
        return value
    raise PolicyError("INVALID_ARGS")


def run(request):
    start = time.monotonic()
    if request["op"] in {"execute", "explain"}:
        validate_sql(request["sql"])
    memory = request.get("memory_limit", "512MB")
    threads = request.get("threads", 2)
    if not isinstance(memory, str) or not re.fullmatch(r"[1-9][0-9]{0,3}(?:MB|GB)", memory):
        raise PolicyError("INVALID_ARGS")
    if type(threads) is not int or not 1 <= threads <= 32:
        raise PolicyError("INVALID_ARGS")
    connection = duckdb.connect(request["path"], read_only=True, config={
        "enable_external_access": "false",
        "autoinstall_known_extensions": "false",
        "autoload_known_extensions": "false",
        "memory_limit": memory,
        "threads": str(threads),
        "temp_directory": request["scratch"],
        "max_temp_directory_size": "256MB",
    })
    try:
        connection.execute("SET lock_configuration=true")
        if request["op"] == "probe":
            connection.execute("SELECT 1").fetchone()
            return {"ok": True}
        if request["op"] == "discover":
            rows = connection.execute("""SELECT c.table_schema, c.table_name, c.column_name,
                c.data_type, c.is_nullable, t.table_type
                FROM information_schema.columns c JOIN information_schema.tables t
                  USING (table_catalog, table_schema, table_name)
                WHERE c.table_catalog = current_database()
                ORDER BY c.table_schema, c.table_name, c.ordinal_position""").fetchall()
            keys = connection.execute("""SELECT schema_name, table_name, constraint_type,
                constraint_name, constraint_column_names, referenced_table, referenced_column_names
                FROM duckdb_constraints()
                WHERE database_name = current_database() AND constraint_type IN ('PRIMARY KEY', 'FOREIGN KEY')
                ORDER BY schema_name, table_name, constraint_index""").fetchall()
            return {"ok": True, "columns": rows, "keys": keys}
        if request["op"] not in {"execute", "explain"}:
            raise PolicyError("INVALID_ARGS")
        sql = "EXPLAIN " + request["sql"] if request["op"] == "explain" else request["sql"]
        cursor = connection.execute(sql, request.get("binds", {}))
        columns = [[col[0], str(col[1])] for col in cursor.description]
        rows, size, reason = [], 0, None
        fetch_rows = request.get("fetch_rows", 1)
        if type(fetch_rows) is not int or not 1 <= fetch_rows <= 1000:
            raise PolicyError("INVALID_ARGS")
        while reason is None and (batch := cursor.fetchmany(min(fetch_rows, request["max_rows"] - len(rows) + 1))):
            for row in batch:
                if len(rows) >= request["max_rows"]:
                    reason = "row_cap"
                    break
                encoded = [encode(cell) for cell in row]
                row_size = len(json.dumps(encoded, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))
                if size + row_size > request["max_bytes"]:
                    reason = "byte_cap"
                    break
                rows.append(encoded)
                size += row_size
        return {"ok": True, "columns": columns, "rows": rows, "size": size, "reason": reason,
                "duration_ms": int((time.monotonic() - start) * 1000)}
    finally:
        connection.close()


def main():
    try:
        data = sys.stdin.buffer.readline(1_048_577)
        if len(data) > 1_048_576:
            raise PolicyError("INVALID_ARGS")
        result = run(json.loads(data))
    except PolicyError as exc:
        result = {"ok": False, "code": str(exc)}
    except (duckdb.ParserException, duckdb.BinderException):
        result = {"ok": False, "code": "SQL_SYNTAX"}
    except Exception:
        result = {"ok": False, "code": "SOURCE_UNAVAILABLE"}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8"))


if __name__ == "__main__":
    main()
