"""Source discovery uses real identity and PostgreSQL grants."""

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.db import get_engine
from app.persistence.models import SourceGrant
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_list_sources_only_exposes_current_grants(seeded_app, seed):
    headers = {
        "Authorization": f"Bearer {fixture_token('alice')}",
        "X-Workspace-Id": str(seed.workspace_a),
    }
    async with AsyncClient(transport=ASGITransport(app=seeded_app), base_url="http://test") as client:
        response = await client.get('/api/sources', headers=headers)
    assert response.status_code == 200
    assert response.json() == [{
        'id': str(seed.source_active), 'alias': 'ACTIVE_ALERT',
        'display_name': 'Active Alert', 'kind': 'oracle',
    }]
    assert 'connection_ref' not in response.text


@pytest.mark.asyncio
async def test_list_sources_requires_authentication(seeded_app):
    async with AsyncClient(transport=ASGITransport(app=seeded_app), base_url="http://test") as client:
        response = await client.get('/api/sources')
    assert response.status_code == 401


@pytest.mark.parametrize("collection", ["catalog", "discoveries"])
@pytest.mark.asyncio
async def test_metadata_does_not_expose_ungranted_sources(seeded_app, seed, collection):
    headers = {"Authorization": f"Bearer {fixture_token('alice')}",
               "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=seeded_app), base_url="http://test") as client:
        response = await client.get(f"/api/sources/{seed.source_ungranted}/{collection}", headers=headers)
    assert response.status_code == 404
    assert response.json()["error"]["message"] == "source not found"


@pytest.mark.asyncio
async def test_overlapping_grants_list_source_once(seeded_app, migrated_settings, seed):
    with Session(bind=get_engine(migrated_settings)) as session:
        session.add(SourceGrant(source_id=seed.source_active, workspace_id=seed.workspace_a,
                                subject_kind='user', subject_id=seed.alice, grant_epoch=1))
        session.commit()
    headers = {'Authorization': f'Bearer {fixture_token("alice")}',
               'X-Workspace-Id': str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=seeded_app), base_url='http://test') as client:
        response = await client.get('/api/sources', headers=headers)
    assert response.status_code == 200
    assert len(response.json()) == 1
