"""Shared test fixtures.

Database: an explicit ``QB_TEST_DATABASE_URL`` wins; otherwise a session-scoped embedded
PostgreSQL 16.2 server (``pgserver``) is started in a temporary directory. Tests never run
against SQLite — the migrations rely on PostgreSQL types and constraints.
"""

from __future__ import annotations

import logging
import os
import pathlib
import tempfile
from collections.abc import Iterator

import pytest

from app.db import dispose_engines, get_engine
from app.main import create_app
from app.settings import Settings
from tests.support import Seed, apply_migrations, seed_identity

# pgserver logs during cleanup; pytest has already closed its capture stream by then.
# Keep its records out of the test report so a passing run cannot end with a logging error.
_pgserver_logger = logging.getLogger("pgserver")
_pgserver_logger.handlers = [logging.NullHandler()]
_pgserver_logger.propagate = False


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    override = os.environ.get("QB_TEST_DATABASE_URL")
    if override:
        yield override
        return

    import pgserver

    data_dir = pathlib.Path(tempfile.mkdtemp(prefix="qbpg-"))
    server = pgserver.get_server(data_dir)
    url = server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
    try:
        yield url
    finally:
        dispose_engines()
        server.cleanup()


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(_env_file=None, database_url=database_url)


@pytest.fixture
def fresh_db(database_url: str) -> Iterator[str]:
    """Create a disposable database so migration tests never share schema state."""
    import uuid

    import psycopg

    admin_url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    name = f"qb_test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(admin_url, autocommit=True) as connection:
        connection.execute(f'CREATE DATABASE "{name}"')

    url = database_url.rsplit("/", 1)[0] + "/" + name
    try:
        yield url
    finally:
        dispose_engines()
        with psycopg.connect(admin_url, autocommit=True) as connection:
            connection.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


@pytest.fixture
def migrated_url(fresh_db: str) -> str:
    apply_migrations(fresh_db)
    return fresh_db


@pytest.fixture
def migrated_settings(migrated_url: str) -> Settings:
    return Settings(_env_file=None, database_url=migrated_url)


@pytest.fixture
def seed(migrated_settings: Settings) -> Seed:
    from sqlalchemy.orm import Session

    engine = get_engine(migrated_settings)
    with Session(bind=engine) as session:
        seeded = seed_identity(session)
        session.commit()
    return seeded


@pytest.fixture
def seeded_app(migrated_settings: Settings, seed: Seed):
    return create_app(migrated_settings)
