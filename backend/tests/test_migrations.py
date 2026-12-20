"""Migration M1 verification: forward/back/forward, schema stability, and DB invariants.

These tests run against real PostgreSQL (embedded 16.2 via ``pgserver`` unless
``QB_TEST_DATABASE_URL`` is set). SQLite is not used because the schema depends on composite
foreign keys and PostgreSQL check-constraint behaviour.
"""

from __future__ import annotations

import pytest
from alembic import command
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.persistence.models import Membership, Source, SourceGrant, User, Workspace
from tests.support import alembic_config

M1_TABLES = {"workspaces", "users", "memberships", "sources", "source_grants"}


def schema_snapshot(url: str) -> dict[str, object]:
    engine = create_engine(url, future=True)
    inspector = inspect(engine)
    snapshot: dict[str, object] = {}
    for table in sorted(inspector.get_table_names()):
        snapshot[table] = {
            "columns": sorted(
                (column["name"], str(column["type"]), column["nullable"])
                for column in inspector.get_columns(table)
            ),
            "unique": sorted(
                tuple(constraint["column_names"])
                for constraint in inspector.get_unique_constraints(table)
            ),
            "foreign_keys": sorted(
                (
                    tuple(fk["constrained_columns"]),
                    fk["referred_table"],
                    tuple(fk["referred_columns"]),
                )
                for fk in inspector.get_foreign_keys(table)
            ),
            "checks": sorted(
                constraint["sqltext"] for constraint in inspector.get_check_constraints(table)
            ),
            "indexes": sorted(
                (index["name"], tuple(index["column_names"]), index["unique"])
                for index in inspector.get_indexes(table)
            ),
        }
    engine.dispose()
    return snapshot


def session_for(url: str) -> Session:
    return Session(bind=create_engine(url, future=True), expire_on_commit=False)


@pytest.fixture
def migrated_db(fresh_db: str) -> str:
    command.upgrade(alembic_config(fresh_db), "head")
    return fresh_db


def test_upgrade_downgrade_upgrade_is_stable(fresh_db: str):
    config = alembic_config(fresh_db)

    command.upgrade(config, "head")
    first = schema_snapshot(fresh_db)
    assert M1_TABLES.issubset(first)

    command.downgrade(config, "base")
    after_downgrade = schema_snapshot(fresh_db)
    assert set(after_downgrade) == {"alembic_version"}

    command.upgrade(config, "head")
    assert schema_snapshot(fresh_db) == first


def test_expected_constraints_exist(migrated_db: str):
    snapshot = schema_snapshot(migrated_db)
    sources = snapshot["sources"]
    assert ("id", "workspace_id") in sources["unique"]
    assert ("workspace_id", "alias") in sources["unique"]

    grants = snapshot["source_grants"]
    assert (
        ("source_id", "workspace_id"),
        "sources",
        ("id", "workspace_id"),
    ) in grants["foreign_keys"]


def test_issuer_subject_unique(migrated_db: str):
    with session_for(migrated_db) as session:
        session.add_all(
            [
                User(issuer="https://issuer.example", subject="u-1"),
                User(issuer="https://issuer.example", subject="u-1"),
            ]
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_membership_unique_per_workspace(migrated_db: str):
    with session_for(migrated_db) as session:
        workspace = Workspace(name="W")
        user = User(issuer="iss", subject="sub")
        session.add_all([workspace, user])
        session.commit()

        session.add_all(
            [
                Membership(workspace_id=workspace.id, user_id=user.id, role="member"),
                Membership(workspace_id=workspace.id, user_id=user.id, role="owner"),
            ]
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_source_alias_unique_per_workspace(migrated_db: str):
    with session_for(migrated_db) as session:
        workspace = Workspace(name="W")
        session.add(workspace)
        session.commit()

        session.add_all(
            [
                Source(
                    workspace_id=workspace.id,
                    kind="oracle",
                    alias="ALERT_FIXTURE",
                    connection_ref="ALERT_FIXTURE",
                ),
                Source(
                    workspace_id=workspace.id,
                    kind="duckdb",
                    alias="ALERT_FIXTURE",
                    connection_ref="ALERT_FIXTURE",
                ),
            ]
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_grant_cannot_cross_workspace(migrated_db: str):
    with session_for(migrated_db) as session:
        workspace_a = Workspace(name="A")
        workspace_b = Workspace(name="B")
        session.add_all([workspace_a, workspace_b])
        session.commit()

        source = Source(
            workspace_id=workspace_a.id,
            kind="oracle",
            alias="ALERT_FIXTURE",
            connection_ref="ALERT_FIXTURE",
        )
        session.add(source)
        session.commit()

        session.add(
            SourceGrant(
                source_id=source.id,
                workspace_id=workspace_b.id,
                subject_kind="workspace",
                grant_epoch=1,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_valid_grant_is_accepted(migrated_db: str):
    with session_for(migrated_db) as session:
        workspace = Workspace(name="A")
        session.add(workspace)
        session.commit()
        source = Source(
            workspace_id=workspace.id, kind="duckdb", alias="DS", connection_ref="DS"
        )
        session.add(source)
        session.commit()
        session.add(
            SourceGrant(
                source_id=source.id,
                workspace_id=workspace.id,
                subject_kind="workspace",
                grant_epoch=1,
            )
        )
        session.commit()
        assert session.query(SourceGrant).count() == 1


@pytest.mark.parametrize(
    "grant_epoch, subject_kind",
    [(0, "workspace"), (1, "team")],
)
def test_grant_checks(migrated_db: str, grant_epoch: int, subject_kind: str):
    with session_for(migrated_db) as session:
        workspace = Workspace(name="A")
        session.add(workspace)
        session.commit()
        source = Source(
            workspace_id=workspace.id, kind="duckdb", alias="DS", connection_ref="DS"
        )
        session.add(source)
        session.commit()
        session.add(
            SourceGrant(
                source_id=source.id,
                workspace_id=workspace.id,
                subject_kind=subject_kind,
                grant_epoch=grant_epoch,
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


@pytest.mark.parametrize(
    "field, value",
    [("role", "admin"), ("role", "")],
)
def test_membership_role_check(migrated_db: str, field: str, value: str):
    with session_for(migrated_db) as session:
        workspace = Workspace(name="A")
        user = User(issuer="iss", subject="sub")
        session.add_all([workspace, user])
        session.commit()
        session.add(
            Membership(workspace_id=workspace.id, user_id=user.id, **{field: value})
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_source_kind_check(migrated_db: str):
    with session_for(migrated_db) as session:
        workspace = Workspace(name="A")
        session.add(workspace)
        session.commit()
        session.add(
            Source(workspace_id=workspace.id, kind="mysql", alias="X", connection_ref="X")
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_m2_rejects_invalid_subjects_and_duplicate_workspace_grants(migrated_db: str):
    with session_for(migrated_db) as session:
        workspace = Workspace(name="W")
        user = User(issuer="iss", subject="nonmember")
        session.add_all([workspace, user])
        session.commit()
        source = Source(workspace_id=workspace.id, kind="duckdb", alias="S", connection_ref="S")
        session.add(source)
        session.commit()
        for kind, subject in [("user", None), ("workspace", user.id), ("user", user.id)]:
            session.add(SourceGrant(source_id=source.id, workspace_id=workspace.id,
                                    subject_kind=kind, subject_id=subject, grant_epoch=1))
            with pytest.raises(IntegrityError):
                session.commit()
            session.rollback()
        session.add(SourceGrant(source_id=source.id, workspace_id=workspace.id,
                                subject_kind="workspace", grant_epoch=1))
        session.commit()
        session.add(SourceGrant(source_id=source.id, workspace_id=workspace.id,
                                subject_kind="workspace", grant_epoch=1))
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


def test_m2_deduplicates_existing_workspace_grants(fresh_db: str):
    import uuid

    config = alembic_config(fresh_db)
    command.upgrade(config, "0001_m1_identity_source")
    engine = create_engine(fresh_db)
    workspace, source = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO workspaces (id, name) VALUES (:id, 'W')"), {"id": workspace})
        conn.execute(text("INSERT INTO sources (id, workspace_id, kind, alias, connection_ref) "
                          "VALUES (:id, :workspace, 'duckdb', 'S', 'S')"),
                     {"id": source, "workspace": workspace})
        for _ in range(2):
            conn.execute(text("INSERT INTO source_grants (id, source_id, workspace_id, subject_kind, grant_epoch) "
                              "VALUES (:id, :source, :workspace, 'workspace', 1)"),
                         {"id": uuid.uuid4(), "source": source, "workspace": workspace})
    command.upgrade(config, "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM source_grants")).scalar_one() == 1
    engine.dispose()


def test_m2_fails_on_existing_invalid_subject(fresh_db: str):
    import uuid

    config = alembic_config(fresh_db)
    command.upgrade(config, "0001_m1_identity_source")
    engine = create_engine(fresh_db)
    workspace, source = uuid.uuid4(), uuid.uuid4()
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO workspaces (id, name) VALUES (:id, 'W')"), {"id": workspace})
        conn.execute(text("INSERT INTO sources (id, workspace_id, kind, alias, connection_ref) "
                          "VALUES (:id, :workspace, 'duckdb', 'S', 'S')"),
                     {"id": source, "workspace": workspace})
        conn.execute(text("INSERT INTO source_grants (id, source_id, workspace_id, subject_kind, grant_epoch) "
                          "VALUES (:id, :source, :workspace, 'user', 1)"),
                     {"id": uuid.uuid4(), "source": source, "workspace": workspace})
    with pytest.raises(RuntimeError, match="invalid subjects or missing memberships"):
        command.upgrade(config, "head")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM source_grants")).scalar_one() == 1
    engine.dispose()
