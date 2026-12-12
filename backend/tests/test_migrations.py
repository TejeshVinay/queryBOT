"""Migration M1 verification: forward/back/forward, schema stability, and DB invariants.

These tests run against real PostgreSQL (embedded 16.2 via ``pgserver`` unless
``QB_TEST_DATABASE_URL`` is set). SQLite is not used because the schema depends on composite
foreign keys and PostgreSQL check-constraint behaviour.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.persistence.models import Membership, Source, SourceGrant, User, Workspace

BACKEND_ROOT = Path(__file__).resolve().parents[1]
M1_TABLES = {"workspaces", "users", "memberships", "sources", "source_grants"}


def alembic_config(url: str) -> Config:
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_ROOT / "alembic"))
    config.set_main_option("sqlalchemy.url", url)
    return config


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
