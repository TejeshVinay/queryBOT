import sqlite3
import time
from math import ceil
from uuid import uuid4

import yaml
from sqlalchemy.orm import Session

from app.agent.catalog import lookup_object, search_catalog, synchronize_catalog
from app.agent.context import estimate_tokens
from app.connectors.base import QueryRequest
from app.connectors.query_service import execute_scoped_query
from app.connectors.registry import ConnectorRegistry
from app.connectors.sqlite import SQLiteConnector
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.models import CatalogRevision, Source


def test_column_search_across_1500_tables_and_revision_refresh(migrated_settings, seed, tmp_path, monkeypatch):
    data = tmp_path / "catalog.sqlite"
    with sqlite3.connect(data) as connection:
        connection.executescript("\n".join(f"CREATE TABLE object_{i:04} (id INTEGER);" for i in range(1499)))
        connection.execute("CREATE TABLE x84_tracking (id INTEGER, reviewStatus TEXT)")
    aliases = tmp_path / "sources.yaml"
    aliases.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(data), "fixture_only": True,
    }}}), encoding="utf-8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(aliases)})
    registry = ConnectorRegistry(settings)
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    engine = get_engine(settings)
    with Session(engine, expire_on_commit=False) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
        def synchronize(refresh=False):
            return synchronize_catalog(session, registry, scope, seed.source_active,
                                       time.monotonic() + 20, refresh=refresh)

        initial = synchronize()
        matches = search_catalog(session, registry, scope, seed.source_active, "review status", time.monotonic() + 10)
        assert [match["name"] for match in matches] == ["x84_tracking"]
        matches = search_catalog(session, registry, scope, seed.source_active, "reveiw status", time.monotonic() + 10)
        assert matches[0]["name"] == "x84_tracking"
        matches = search_catalog(session, registry, scope, seed.source_active, "", time.monotonic() + 10,
                                 concepts=["review status", "object_0000"])
        assert {match["name"] for match in matches[:2]} == {"x84_tracking", "object_0000"}
        discover = SQLiteConnector.discover
        calls = 0

        def counted(connector, deadline):
            nonlocal calls
            calls += 1
            return discover(connector, deadline)

        with monkeypatch.context() as patch:
            patch.setattr(SQLiteConnector, "discover", counted)
            queries = [
                (["reviewStatus"], {"x84_tracking"}, "reviewStatus"),
                (["reveiw status"], {"x84_tracking"}, "reviewStatus"),
                (["tracking", "object_0001"], {"x84_tracking", "object_0001"}, "reviewStatus"),
                (["object_1367"], {"object_1367"}, "id"),
                (["object_1497", "object_0210"], {"object_1497", "object_0210"}, "id"),
            ]
            times, tokens, exact_hits, concept_hits, precision = [], [], 0, 0, []
            for concepts, expected, column in queries:
                started = time.perf_counter()
                retrieved = search_catalog(session, registry, scope, seed.source_active, "",
                                           time.monotonic() + 10, concepts=concepts)
                times.append((time.perf_counter() - started) * 1000)
                tokens.append(estimate_tokens(retrieved))
                names = {item["name"] for item in retrieved}
                exact_hits += int(expected.issubset(names))
                concept_hits += len(expected & names)
                precision.append(len(expected & names) / max(len(names), 1))
                assert any(item["name"] in expected and any(candidate["name"] == column for candidate in item["columns"])
                           for item in retrieved)
            assert exact_hits == len(queries) and calls == 0
            assert lookup_object(session, registry, scope, seed.source_active, "X84_TRACKING", None,
                                 time.monotonic() + 10).columns[1].name == "reviewStatus"
            assert calls == 0
            assert max(tokens) < settings.model_context_input_tokens
            print(f"Catalog baseline: {exact_hits}/{len(queries)} queries, "
                  f"{concept_hits}/{sum(len(case[1]) for case in queries)} concepts, "
                  f"mean table precision {sum(precision) / len(precision):.3f}, "
                  f"p95 warm retrieval {sorted(times)[ceil(0.95 * len(times)) - 1]:.1f} ms, "
                  f"max estimated tokens {max(tokens)}, source metadata calls {calls}")
            query = QueryRequest(uuid4(), 'SELECT count("reviewStatus") FROM "x84_tracking"', {},
                                 time.monotonic() + 10, 1, 100)
            actual = execute_scoped_query(registry, scope, session, seed.source_active, query, expected_grant_epoch=1)
            assert actual.rows == ((0,),)
        assert synchronize(refresh=True) == initial
        with sqlite3.connect(data) as connection:
            connection.execute("ALTER TABLE x84_tracking RENAME COLUMN reviewStatus TO decision_code")
        assert synchronize(refresh=True) != initial
        assert session.get(CatalogRevision, initial) is not None
        matches = search_catalog(session, registry, scope, seed.source_active, "review status", time.monotonic() + 10)
        assert matches == []

        embedded = []

        class FixtureEmbeddings:
            model = "test/meaning"

            def embed(self, inputs, *, timeout):
                assert timeout > 0
                embedded.extend(inputs)
                return [[1.0, 0.0] if text in {"decision code text", "moderation outcome"} else [0.0, 1.0]
                        for text in inputs]

        monkeypatch.setattr("app.agent.catalog.configured_embeddings", lambda settings: FixtureEmbeddings())
        assert synchronize(refresh=True) != initial
        matches = search_catalog(session, registry, scope, seed.source_active, "moderation outcome",
                                 time.monotonic() + 10)
        assert [match["name"] for match in matches] == ["x84_tracking"]
        embedded.clear()
        with sqlite3.connect(data) as connection:
            connection.execute("ALTER TABLE x84_tracking ADD COLUMN assessment TEXT")
        synchronize(refresh=True)
        assert embedded == ["assessment text"]
