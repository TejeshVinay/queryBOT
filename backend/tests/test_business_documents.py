import time

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.agent.database_tools import SchemaArguments, database_tools
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.main import create_app
from app.persistence.repositories import SourceRepository
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_business_document_publication_search_and_revocation(migrated_settings, seed):
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    scope = RequestScope(user_id=seed.bob, workspace_id=seed.workspace_a, roles=frozenset({Role.MEMBER}),
                         auth_kind=AuthKind.FIXTURE)
    evidence = []
    tool = database_tools(migrated_settings, on_source=lambda *reference: evidence.append(reference)
                         ).permitted(scope)["search_business_documents"]
    args = SchemaArguments(source_id=seed.source_active, search="escalating reviewer")
    base = f"/api/sources/{seed.source_active}/business-documents"
    body = {"title": "Alert manual", "provenance": "Synthetic analyst manual",
            "text": "This policy applies to open alerts.\n\nEscalation requires a reviewer decision."}
    async with AsyncClient(transport=ASGITransport(app=create_app(migrated_settings)), base_url="http://test") as client:
        assert (await client.post(base, json=body, headers=bob)).status_code == 403
        created = await client.post(base, json=body, headers=alice)
        assert created.status_code == 201 and created.json()["status"] == "draft"
        path = base + "/" + created.json()["id"]
        assert tool.execute(scope, args, time.monotonic() + 5) == []
        assert (await client.get(path, headers=bob)).status_code == 404
        assert (await client.post(path + "/publish", headers=alice)).json()["status"] == "published"
        excerpt, = tool.execute(scope, args, time.monotonic() + 5)
        assert excerpt["document_id"] == created.json()["id"] and excerpt["position"] == 1
        assert excerpt["text"] == "Escalation requires a reviewer decision."
        assert evidence == [(seed.source_active, 1)]
        assert (await client.get(path + "?offset=1", headers=bob)).json()["parts"][0]["position"] == 1
        assert (await client.post(path + "/retire", headers=bob)).status_code == 403
        assert (await client.post(path + "/retire", headers=alice)).json()["status"] == "retired"
        assert tool.execute(scope, args, time.monotonic() + 5) == []
        second = (await client.post(base, json=body, headers=alice)).json()
        assert (await client.post(base + f"/{second['id']}/publish", headers=alice)).status_code == 200
        with Session(get_engine(migrated_settings)) as session:
            SourceRepository.bump_grant_epoch(session, source_id=seed.source_active, workspace_id=seed.workspace_a)
            session.commit()
        assert tool.execute(scope, args, time.monotonic() + 5) == []
