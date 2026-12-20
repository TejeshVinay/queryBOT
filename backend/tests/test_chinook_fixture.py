import sqlite3
import time
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from app.connectors.base import QueryRequest
from app.connectors.registry import ConnectorRegistry
from app.connectors.sqlite import SQLiteConnector
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from scripts.register_chinook import register


def test_chinook_fixture_schema_and_query():
    path = Path(__file__).resolve().parents[2] / "fixtures" / "chinook" / "Chinook.sqlite"
    with sqlite3.connect(path) as db:
        expected = db.execute("SELECT COUNT(*) FROM Artist").fetchone()[0]
    assert expected == 275
    connector = SQLiteConnector(path)
    objects = {obj.name: obj for obj in connector.discover(time.monotonic() + 10)}
    assert "Artist" in objects and "Album" in objects
    assert any(key.target_object == "Artist" for key in objects["Album"].foreign_keys)
    result = connector.execute_scoped(QueryRequest(uuid4(), "SELECT COUNT(*) FROM Artist", {},
        time.monotonic() + 10, 10, 1000), {"Artist": {"ArtistId", "Name"}})
    assert result.rows == ((expected,),)


def test_register_chinook_local_owner(migrated_settings, seed, tmp_path):
    settings = migrated_settings.model_copy(update={"source_config_path": str(tmp_path / "sources.yaml")})
    with pytest.raises(ValueError):
        register(settings, seed.workspace_a, seed.bob)
    source_id = register(settings, seed.workspace_a, seed.alice)
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    with Session(get_engine(settings)) as session:
        source = ConnectorRegistry(settings).resolve(scope, source_id, session)
        result = source.connector.execute_readonly(QueryRequest(uuid4(), "SELECT COUNT(*) FROM Artist", {},
                                                                 time.monotonic()+5, 10, 1000))
        assert result.rows == ((275,),)
    with pytest.raises(ValueError, match="already exists"):
        register(settings, seed.workspace_a, seed.alice)
