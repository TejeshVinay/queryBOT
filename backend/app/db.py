"""Database engine, session dependency and transaction helper.

Engines are created lazily and cached per URL so tests can point at different databases
without leaking pools. Nothing here opens a connection at import time.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from fastapi import Request
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session

from app.settings import Settings

_ENGINES: dict[str, Engine] = {}


def _connect_args(database_url: str) -> dict[str, object]:
    if database_url.startswith("postgresql"):
        return {"connect_timeout": 2}
    return {}


def get_engine(settings: Settings) -> Engine:
    url = settings.database_url
    engine = _ENGINES.get(url)
    if engine is None:
        engine = create_engine(
            url,
            pool_pre_ping=True,
            pool_size=5,
            max_overflow=5,
            pool_timeout=2,
            future=True,
            connect_args=_connect_args(url),
        )
        _ENGINES[url] = engine
    return engine


def dispose_engines() -> None:
    for engine in _ENGINES.values():
        engine.dispose()
    _ENGINES.clear()


def get_session(request: Request) -> Iterator[Session]:
    """FastAPI dependency. Rolls back on exception, always closes."""
    settings: Settings = request.app.state.settings
    session = Session(bind=get_engine(settings), expire_on_commit=False)
    try:
        yield session
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


@contextmanager
def transaction(session: Session) -> Iterator[Session]:
    """Commit on success, roll back on failure; nest safely.

    ``Session.in_transaction()`` is not a reliable nesting signal: any prior SELECT
    autobegins a transaction, so a read-then-write service would never commit. Track our
    own nesting depth instead — the outermost ``transaction()`` owns commit/rollback.
    """
    depth_key = "querybot.transaction_depth"
    depth = int(session.info.get(depth_key, 0))
    if depth:
        session.info[depth_key] = depth + 1
        try:
            yield session
        finally:
            session.info[depth_key] = depth
        return

    session.info[depth_key] = 1
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.info[depth_key] = 0


def ping(engine: Engine) -> None:
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
