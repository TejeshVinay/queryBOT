import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db import get_engine, transaction
from app.main import create_app
from app.settings import Settings


def client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


@pytest.mark.asyncio
async def test_readyz_reports_ready(settings: Settings):
    async with client(create_app(settings)) as http:
        response = await http.get("/api/readyz")
    assert response.status_code == 200
    body = response.json()
    assert body["db"] == "ok"
    assert "worker_isolated" in body


@pytest.mark.asyncio
async def test_readyz_reports_unavailable_without_leaking_dsn():
    broken = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:topsecret@127.0.0.1:1/querybot",
    )
    async with client(create_app(broken)) as http:
        response = await http.get("/api/readyz")
    assert response.status_code == 503
    assert response.json()["db"] == "error"
    assert "topsecret" not in response.text
    assert "127.0.0.1" not in response.text


def test_transaction_commits(settings: Settings):
    engine = get_engine(settings)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE IF NOT EXISTS tx_probe (id integer PRIMARY KEY)"))

    from sqlalchemy.orm import Session

    with Session(bind=engine) as session:
        with transaction(session):
            session.execute(text("INSERT INTO tx_probe (id) VALUES (1)"))

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM tx_probe")).scalar_one() == 1


def test_transaction_rolls_back(settings: Settings):
    engine = get_engine(settings)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE IF NOT EXISTS tx_probe_2 (id integer PRIMARY KEY)"))

    from sqlalchemy.orm import Session

    with pytest.raises(RuntimeError):
        with Session(bind=engine) as session:
            with transaction(session):
                session.execute(text("INSERT INTO tx_probe_2 (id) VALUES (1)"))
                raise RuntimeError("boom")

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM tx_probe_2")).scalar_one() == 0


def test_transaction_nests(settings: Settings):
    engine = get_engine(settings)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE IF NOT EXISTS tx_probe_3 (id integer PRIMARY KEY)"))

    with Session(bind=engine) as session:
        with transaction(session):
            session.execute(text("INSERT INTO tx_probe_3 (id) VALUES (1)"))
            with transaction(session):
                session.execute(text("INSERT INTO tx_probe_3 (id) VALUES (2)"))

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM tx_probe_3")).scalar_one() == 2


def test_transaction_commits_after_prior_read(settings: Settings):
    """A SELECT autobegins a transaction; the writer after it must still commit."""
    engine = get_engine(settings)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE IF NOT EXISTS tx_probe_4 (id integer PRIMARY KEY)"))

    with Session(bind=engine) as session:
        session.execute(text("SELECT 1"))
        assert session.in_transaction()
        with transaction(session):
            session.execute(text("INSERT INTO tx_probe_4 (id) VALUES (1)"))

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM tx_probe_4")).scalar_one() == 1


def test_nested_transaction_after_read_commits_once(settings: Settings):
    engine = get_engine(settings)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE IF NOT EXISTS tx_probe_5 (id integer PRIMARY KEY)"))

    with Session(bind=engine) as session:
        session.execute(text("SELECT 1"))
        with transaction(session):
            session.execute(text("INSERT INTO tx_probe_5 (id) VALUES (1)"))
            with transaction(session):
                session.execute(text("INSERT INTO tx_probe_5 (id) VALUES (2)"))

    with engine.connect() as connection:
        assert connection.execute(text("SELECT count(*) FROM tx_probe_5")).scalar_one() == 2