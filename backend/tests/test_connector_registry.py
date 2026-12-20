import sqlite3
import time
from uuid import uuid4

import duckdb
import pytest
import yaml
from sqlalchemy.orm import Session

from app.connectors.base import QueryRequest
from app.connectors.registry import ConnectorRegistry
from app.connectors.query_service import execute_scoped_query
from app.contracts.enums import AuthKind, Role
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.models import Source


def test_fixture_registry_enforces_scope_epoch_and_configuration(migrated_settings, seed, tmp_path):
    path = tmp_path / "fixture.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE sample (id INTEGER)")
        connection.execute("INSERT INTO sample VALUES (42)")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(path), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config)})
    registry = ConnectorRegistry(settings)
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    with Session(get_engine(settings)) as session:
        source = session.get(Source, seed.source_active)
        source.kind = "sqlite"
        session.commit()
        resolved = registry.resolve(scope, source.id, session, expected_grant_epoch=1)
        result = resolved.connector.execute_readonly(QueryRequest(uuid4(), "SELECT id FROM sample", {},
                                                                  time.monotonic() + 5, 10, 1000))
        assert result.rows == ((42,),)
        query = QueryRequest(uuid4(), "SELECT id FROM sample", {}, time.monotonic() + 5, 10, 1000)
        assert execute_scoped_query(registry, scope, session, source.id, query,
                                    allowed_columns={"sample": {"id"}}, expected_grant_epoch=1).rows == ((42,),)
        with pytest.raises(AppError):
            execute_scoped_query(registry, scope, session, source.id, query,
                                 allowed_columns={"sample": {"other"}}, expected_grant_epoch=1)
        with pytest.raises(AppError) as exc:
            registry.resolve(scope, seed.source_revoked, session)
        assert exc.value.code == ErrorCode.NOT_FOUND
        with pytest.raises(AppError) as exc:
            registry.resolve(scope, source.id, session, expected_grant_epoch=2)
        assert exc.value.code == ErrorCode.CONFLICT
        config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
            "kind": "sqlite", "database_path": str(path), "fixture_only": False}}}), encoding="utf8")
        with pytest.raises(AppError) as exc:
            registry.resolve(scope, source.id, session)
        assert exc.value.code == ErrorCode.SOURCE_UNAVAILABLE


def test_scoped_duckdb_fixture_keeps_system_metadata_out_of_queries(migrated_settings, seed, tmp_path):
    path = tmp_path / "fixture.duckdb"
    with duckdb.connect(str(path)) as connection:
        connection.execute("CREATE TABLE sample AS SELECT 42 AS id")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "duckdb", "database_path": str(path), "fixture_only": True,
    }}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config)})
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    registry = ConnectorRegistry(settings)
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "duckdb"
        session.commit()
        request = QueryRequest(uuid4(), "SELECT id FROM sample WHERE id > $minimum", {"minimum": 30},
                               time.monotonic() + 10, 10, 1000)
        assert execute_scoped_query(registry, scope, session, seed.source_active, request,
                                    expected_grant_epoch=1).rows == ((42,),)
        plan = execute_scoped_query(registry, scope, session, seed.source_active, request,
                                    expected_grant_epoch=1, explain=True)
        assert plan.rows and "physical_plan" in str(plan.rows)
        request = QueryRequest(uuid4(), "SELECT * FROM information_schema.columns", {},
                               time.monotonic() + 10, 10, 1000)
        with pytest.raises(AppError) as exc:
            execute_scoped_query(registry, scope, session, seed.source_active, request, expected_grant_epoch=1)
        assert exc.value.code == ErrorCode.SQL_POLICY
