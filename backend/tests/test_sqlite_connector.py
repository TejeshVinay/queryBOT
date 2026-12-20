import sqlite3
from threading import Event, Timer
import time
from uuid import uuid4

import pytest

from app.connectors.base import QueryRequest
from app.connectors.errors import ConnectorError
from app.connectors.sqlite import SQLiteConnector
from app.contracts.errors import ErrorCode


@pytest.fixture
def connector(tmp_path):
    path = tmp_path / "example.sqlite"
    with sqlite3.connect(path) as db:
        db.executescript('CREATE TABLE parent (id INTEGER PRIMARY KEY); '
                         'CREATE TABLE child (id INTEGER PRIMARY KEY, parent_id INTEGER REFERENCES parent(id)); '
                         'INSERT INTO parent VALUES (1), (2);')
    return SQLiteConnector(path)


def request(sql, *, binds=None, rows=10, bytes_=1000, deadline=None):
    return QueryRequest(uuid4(), sql, binds or {}, deadline or time.monotonic() + 5, rows, bytes_)


def test_discovery_includes_primary_and_foreign_keys(connector):
    objects = {item.name: item for item in connector.discover(time.monotonic() + 5)}
    assert objects["child"].primary_key == ("id",)
    assert objects["child"].foreign_keys[0].target_object == "parent"
    assert objects["child"].foreign_keys[0].columns == ("parent_id",)


def test_parameterized_query_and_caps(connector):
    result = connector.execute_readonly(request("SELECT id FROM parent WHERE id >= :value ORDER BY id", binds={"value": 1}, rows=1))
    assert result.rows == ((1,),)
    assert result.truncation_reason == "row_cap"
    assert connector.execute_readonly(request("SELECT id FROM parent", bytes_=2)).truncation_reason == "byte_cap"


@pytest.mark.parametrize("sql", ["DELETE FROM parent", "SELECT 1; DELETE FROM parent", "PRAGMA writable_schema=ON", "SELECT load_extension('x')"])
def test_sqlite_rejects_writes_and_extensions(connector, sql):
    with pytest.raises(ConnectorError) as exc:
        connector.execute_readonly(request(sql))
    assert exc.value.code == ErrorCode.SQL_POLICY


def test_recursive_query_timeout(connector):
    with pytest.raises(ConnectorError) as exc:
        connector.execute_readonly(request("WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) SELECT max(x) FROM n", deadline=time.monotonic() + 0.02))
    assert exc.value.code == ErrorCode.SQL_TIMEOUT


def test_scoped_query_enforces_table_and_column_access(connector):
    policy = {"parent": {"id"}}
    assert connector.execute_scoped(request("SELECT id FROM parent"), policy).rows == ((1,), (2,))
    assert connector.execute_scoped(request("SELECT count(*) FROM parent"), policy).rows == ((2,),)
    with pytest.raises(ConnectorError):
        connector.execute_scoped(request("SELECT parent_id FROM child"), policy)
    with pytest.raises(ConnectorError):
        connector.execute_scoped(request("SELECT parent_id FROM child"), {"child": {"id"}})


def test_large_single_value_is_rejected_before_materialization(connector):
    with pytest.raises(ConnectorError):
        connector.execute_scoped(request("SELECT hex(zeroblob(2000000))"), {"parent": {"id"}})


def test_scoped_query_observes_external_cancellation(connector):
    cancelled = Event()
    timer = Timer(0.05, cancelled.set)
    timer.start()
    try:
        with pytest.raises(ConnectorError) as exc:
            connector.execute_scoped(request(
                "WITH RECURSIVE n(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM n) SELECT max(x) FROM n",
                deadline=time.monotonic() + 5), {"parent": {"id"}}, cancelled=cancelled)
        assert exc.value.code == ErrorCode.CANCELLED
    finally:
        timer.cancel()
        timer.join()
