"""Register the bundled Chinook fixture for an existing local workspace owner."""
from __future__ import annotations

import argparse
import hashlib
import os
import tempfile
import uuid
from pathlib import Path

import yaml
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.persistence.models import Membership, Source, SourceGrant
from app.settings import Settings


def register(settings: Settings, workspace_id: uuid.UUID, user_id: uuid.UUID) -> uuid.UUID:
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "chinook" / "Chinook.sqlite"
    return register_fixture(settings, workspace_id, user_id, fixture, kind="sqlite",
                            alias="CHINOOK", display_name="Chinook")


def register_fixture(settings, workspace_id, user_id, fixture, *, kind, alias, display_name):
    if not settings.is_local:
        raise ValueError("fixture registration is restricted to local/test")
    fixture = fixture.resolve()
    if not fixture.is_file():
        raise ValueError("fixture is missing")
    config_path = Path(settings.source_config_path).resolve()
    lock = int.from_bytes(hashlib.sha256(str(config_path).encode()).digest()[:8], "big", signed=True)
    expected = {"kind": kind, "database_path": str(fixture), "fixture_only": True}
    with Session(get_engine(settings)) as session:
        member = session.scalar(select(Membership).where(Membership.workspace_id == workspace_id,
                                                          Membership.user_id == user_id).with_for_update())
        if member is None or member.role not in ("owner", "data_owner"):
            raise ValueError("workspace owner or data owner required")
        session.execute(select(func.pg_advisory_xact_lock(lock)))
        document = yaml.safe_load(config_path.read_text(encoding="utf8")) if config_path.exists() else {"sources": {}}
        if not isinstance(document, dict) or set(document) != {"sources"} or not isinstance(document["sources"], dict):
            raise ValueError("invalid datasource configuration")
        existing = document["sources"].get(alias)
        if existing is not None and existing != expected:
            raise ValueError("fixture alias already has a different configuration")
        if session.scalar(select(Source).where(Source.workspace_id == workspace_id, Source.alias == alias)):
            raise ValueError("fixture source already exists in workspace")
        source = Source(workspace_id=workspace_id, kind=kind, alias=alias, display_name=display_name,
                        connection_ref=alias, created_by=user_id)
        session.add(source)
        session.flush()
        session.add(SourceGrant(source_id=source.id, workspace_id=workspace_id, subject_kind="workspace", grant_epoch=1))
        document["sources"][alias] = expected
        config_path.parent.mkdir(parents=True, exist_ok=True)
        # Replace atomically; preserve other aliases. A failed write rolls back the transaction.
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=config_path.parent,
                                             prefix=".sources-", delete=False) as temporary:
                temp_path = Path(temporary.name)
                temporary.write(yaml.safe_dump(document, sort_keys=True))
            os.replace(temp_path, config_path)
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)
        session.commit()
        return source.id


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", required=True, type=uuid.UUID)
    parser.add_argument("--user", required=True, type=uuid.UUID)
    args = parser.parse_args()
    print(register(Settings(), args.workspace, args.user))


if __name__ == "__main__":
    main()
