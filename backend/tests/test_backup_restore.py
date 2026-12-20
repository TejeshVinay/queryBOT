"""Exercise PostgreSQL backup and restore using disposable fixture databases."""
import os
import subprocess
from pathlib import Path
from uuid import uuid4

import pgserver
import psycopg
from psycopg import sql
from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.db import get_engine
from app.persistence.models import Conversation
from app.persistence.repositories import ConversationRepository


def test_postgres_backup_restores_private_conversation(migrated_settings, seed, database_url, tmp_path):
    original_url = make_url(migrated_settings.database_url)
    with Session(get_engine(migrated_settings)) as session:
        conversation = Conversation(workspace_id=seed.workspace_a, user_id=seed.alice, title="Restore test")
        session.add(conversation)
        session.flush()
        conversation_id = conversation.id
        ConversationRepository.append(session, workspace_id=seed.workspace_a, user_id=seed.alice,
            conversation_id=conversation_id, messages=[("user", "Fixture question"), ("assistant", "Fixture answer")])
        session.commit()

    binary_dir = Path(pgserver.__file__).parent / "pginstall" / "bin"
    exe = ".exe" if os.name == "nt" else ""
    cli = ["--host", original_url.host or "127.0.0.1", "--port", str(original_url.port or 5432),
           "--username", original_url.username or "postgres", "--no-password"]
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT") if k in os.environ}
    if original_url.password:
        env["PGPASSWORD"] = original_url.password
    backup = tmp_path / "querybot-fixture.dump"
    subprocess.run([str(binary_dir / f"pg_dump{exe}"), *cli, "--format=custom", "--no-owner",
                    "--file", str(backup), original_url.database], env=env, check=True, capture_output=True, timeout=30)

    admin = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    name = f"qb_restore_{uuid4().hex[:12]}"
    with psycopg.connect(admin, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    engine = None
    try:
        subprocess.run([str(binary_dir / f"pg_restore{exe}"), *cli, "--exit-on-error", "--no-owner",
                        "--no-privileges", "--dbname", name, str(backup)],
                       env=env, check=True, capture_output=True, timeout=30)
        engine = create_engine(original_url.set(database=name))
        with Session(engine) as session:
            assert session.scalar(select(Conversation.title).where(Conversation.id == conversation_id)) == "Restore test"
            assert [message.content for message in ConversationRepository.messages(session, workspace_id=seed.workspace_a,
                user_id=seed.alice, conversation_id=conversation_id)] == ["Fixture question", "Fixture answer"]
            with Session(get_engine(migrated_settings)) as original:
                assert session.scalar(text("SELECT version_num FROM alembic_version")) == original.scalar(
                    text("SELECT version_num FROM alembic_version"))
    finally:
        if engine is not None:
            engine.dispose()
        with psycopg.connect(admin, autocommit=True) as connection:
            connection.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))
