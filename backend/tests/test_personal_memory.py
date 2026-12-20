import time

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.agent.database_tools import SchemaArguments, database_tools
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.repositories import SourceRepository
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_personal_memory_is_private_retrievable_and_revocable(seeded_app, migrated_settings, seed):
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    base = f"/api/sources/{seed.source_active}/notes"
    async with AsyncClient(transport=ASGITransport(app=seeded_app), base_url="http://test") as client:
        body = {"title": "Chinook note", "body": "Invoice totals use the original currency."}
        saved = await client.post(base, json=body, headers=alice)
        assert saved.status_code == 201
        assert (await client.get(base, headers=bob)).json() == []
        note_path = f"{base}/{saved.json()['id']}"
        assert (await client.delete(note_path, headers=bob)).status_code == 404
        scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                             roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
        tool = database_tools(migrated_settings).permitted(scope)["search_personal_notes"]
        args = SchemaArguments(source_id=seed.source_active, search="invoice currency")
        assert tool.execute(scope, args, time.monotonic() + 5)[0]["kind"] == "user_note"
        assert (await client.delete(note_path, headers=alice)).status_code == 204
        assert tool.execute(scope, args, time.monotonic() + 5) == []
        assert (await client.post(base, json=body, headers=alice)).status_code == 201
        with Session(get_engine(migrated_settings)) as session:
            SourceRepository.bump_grant_epoch(session, source_id=seed.source_active, workspace_id=seed.workspace_a)
            session.commit()
        assert tool.execute(scope, args, time.monotonic() + 5) == []
