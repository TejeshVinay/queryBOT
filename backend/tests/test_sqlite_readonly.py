import sqlite3

import pytest

from app.sqlite_readonly import SQLiteReadOnly


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "test database.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute('CREATE TABLE artists (id INTEGER, name TEXT)')
        connection.executemany('INSERT INTO artists VALUES (?, ?)', [(1, 'A'), (2, 'B')])
    return path


def test_query_returns_bounded_preview_and_completeness(database):
    result = SQLiteReadOnly(database).query('SELECT name FROM artists ORDER BY id', max_rows=1)
    assert result.columns == ['name']
    assert result.rows == [('A',)]
    assert result.truncated is True


def test_exact_row_limit_is_complete(database):
    result = SQLiteReadOnly(database).query('SELECT id FROM artists ORDER BY id', max_rows=2)
    assert result.rows == [(1,), (2,)]
    assert result.truncated is False


@pytest.mark.parametrize('sql', [
    'DELETE FROM artists',
    "ATTACH DATABASE ':memory:' AS other",
    'PRAGMA writable_schema=ON',
    'SELECT 1; DELETE FROM artists',
])
def test_rejects_non_readonly_operations(database, sql):
    with pytest.raises(sqlite3.Error):
        SQLiteReadOnly(database).query(sql)
    with sqlite3.connect(database) as connection:
        assert connection.execute('SELECT count(*) FROM artists').fetchone() == (2,)


def test_missing_database_is_not_created(tmp_path):
    path = tmp_path / 'missing.sqlite'
    with pytest.raises(sqlite3.Error):
        SQLiteReadOnly(path).query('SELECT 1')
    assert not path.exists()


def test_rejects_nonpositive_row_limit(database):
    with pytest.raises(ValueError):
        SQLiteReadOnly(database).query('SELECT 1', max_rows=0)
