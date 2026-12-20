import time
from uuid import uuid4

import duckdb
import pytest

from app.connectors.base import QueryRequest
from app.connectors.duckdb import DuckDBConnector
from app.connectors.errors import ConnectorError
from app.contracts.errors import ErrorCode


@pytest.fixture
def connector(tmp_path):
    path = tmp_path / "sample.duckdb"
    db = duckdb.connect(str(path))
    db.execute('CREATE TABLE alerts ("Alert ID" VARCHAR PRIMARY KEY, amount INTEGER)')
    db.execute("INSERT INTO alerts VALUES ('0001', 10), ('0002', 20), ('0003', 30)")
    db.execute('CREATE TABLE details (id INTEGER, alert_id VARCHAR REFERENCES alerts("Alert ID"))')
    db.execute('CREATE VIEW alert_summary AS SELECT amount FROM alerts')
    db.close()
    return DuckDBConnector(path)


def query(connector, sql, *, rows=10, bytes_=10000, binds=None, deadline=None):
    return connector.execute_readonly(QueryRequest(uuid4(), sql, binds or {},
        deadline or time.monotonic() + 10, rows, bytes_))


def test_discovery_and_parameterized_query(connector):
    objects = {obj.name: obj for obj in connector.discover(time.monotonic() + 10)}
    assert objects["alerts"].columns[0].name == "Alert ID"
    assert objects["alerts"].primary_key == ("Alert ID",)
    assert objects["details"].foreign_keys[0].target_columns == ("Alert ID",)
    assert objects["alert_summary"].kind == "view"
    result = query(connector, 'SELECT "Alert ID" FROM alerts WHERE amount >= $min ORDER BY amount', binds={"min": 20})
    assert result.rows == (("0002",), ("0003",))
    assert not result.truncated


def test_caps_duplicate_names_and_semicolon_literal(connector):
    result = query(connector, "SELECT amount AS x, amount AS x FROM alerts ORDER BY amount", rows=2)
    assert result.truncated and result.truncation_reason == "row_cap"
    assert [c.canonical_name for c in result.columns] == ["x", "x_1"]
    assert not query(connector, "SELECT ';'", rows=1).truncated
    assert query(connector, 'SELECT "Alert ID" FROM alerts', bytes_=2).truncation_reason == "byte_cap"


@pytest.mark.parametrize("sql", ["DELETE FROM alerts", "SELECT 1; DELETE FROM alerts",
    "ATTACH 'x' AS other", "SELECT * FROM read_csv('secret.csv')", "COPY alerts TO 'out.csv'"])
def test_rejects_unsafe_statements(connector, sql):
    with pytest.raises(ConnectorError) as error:
        query(connector, sql)
    assert error.value.code == ErrorCode.SQL_POLICY


def test_deadline_expires(connector):
    with pytest.raises(ConnectorError) as error:
        query(connector, "SELECT 1", deadline=time.monotonic() - 1)
    assert error.value.code == ErrorCode.SQL_TIMEOUT
