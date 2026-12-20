import pytest

from app.connectors.errors import ConnectorError
from app.connectors.sql_policy import validate_readonly


def test_select_cte_and_semicolon_literal():
    validate_readonly("WITH a AS (SELECT id FROM artists) SELECT ';', id FROM a", "sqlite", {"artists"})


@pytest.mark.parametrize("sql", ["SELECT * FROM secret", "SELECT * FROM artists; DELETE FROM artists",
    "WITH a AS (SELECT * FROM secret) SELECT * FROM a",
    "WITH secret AS (SELECT id FROM artists) SELECT * FROM main.secret", "SELECT load_extension('x')",
    "SELECT * FROM read_csv('file.csv')", "ATTACH 'file' AS other"])
def test_rejects_unauthorized_objects_or_unsafe_sql(sql):
    with pytest.raises(ConnectorError):
        validate_readonly(sql, "sqlite", {"artists"})
