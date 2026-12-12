"""Alembic environment.

The URL comes from the explicit Alembic config when a caller sets it (tests do), otherwise
from :class:`app.settings.Settings` (``QB_DATABASE_URL`` / ``.env``). No URL is stored in
``alembic.ini`` beyond a placeholder.
"""

from __future__ import annotations

import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.persistence.models import Base  # noqa: E402
from app.settings import Settings  # noqa: E402

config = context.config
if config.config_file_name is not None:
    try:
        # disable_existing_loggers defaults to True and would silence the application logger
        # for any process that runs migrations (tests, bootstrap scripts, deployments).
        fileConfig(config.config_file_name, disable_existing_loggers=False)
    except Exception:  # pragma: no cover - logging config is optional in tests
        pass

target_metadata = Base.metadata


def database_url() -> str:
    configured = config.get_main_option("sqlalchemy.url") or ""
    if "://" in configured and not configured.startswith("driver://"):
        return configured
    return Settings(_env_file=None).database_url


def run_migrations_offline() -> None:
    context.configure(
        url=database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        compare_type=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool, future=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
