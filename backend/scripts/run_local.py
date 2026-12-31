"""Start the loopback-only QueryBOT demo after applying database migrations."""
from __future__ import annotations

import uvicorn
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.main import create_app
from app.persistence.models import Membership, Source, User, Workspace
from app.settings import Settings
from scripts.register_chinook import register


def prepare_demo(settings: Settings):
    if not settings.is_local or not settings.fixture_auth_enabled:
        raise ValueError("The local demo requires local/test fixture auth.")

    with Session(get_engine(settings)) as session:
        user = session.scalar(select(User).where(User.issuer == "fixture", User.subject == "demo"))
        if user is None:
            user = User(issuer="fixture", subject="demo", display_name="QueryBOT Demo")
            session.add(user)
            session.flush()

        memberships = session.execute(select(Membership, Workspace).join_from(
            Membership, Workspace).where(Membership.user_id == user.id)).all()
        if not memberships:
            workspace = Workspace(name="QueryBOT Demo")
            session.add(workspace)
            session.flush()
            session.add(Membership(workspace_id=workspace.id, user_id=user.id, role="owner"))
        elif len(memberships) == 1 and memberships[0][0].role == "owner" and memberships[0][1].name == "QueryBOT Demo":
            workspace = memberships[0][1]
        else:
            raise ValueError("The fixture demo user must own only the QueryBOT Demo workspace. Use a dedicated local database.")

        workspace_id, user_id = workspace.id, user.id
        has_chinook = session.scalar(select(Source.id).where(
            Source.workspace_id == workspace_id, Source.alias == "CHINOOK",
        ))
        session.commit()

    if has_chinook is None:
        register(settings, workspace_id, user_id)
    return workspace_id, user_id


def main() -> None:
    settings = Settings(local_prototype=True)
    workspace_id, user_id = prepare_demo(settings)
    print(f"Local demo ready (workspace {workspace_id}, owner {user_id}).", flush=True)
    uvicorn.run(create_app(settings), host="127.0.0.1", port=8000)


if __name__ == "__main__":
    main()
