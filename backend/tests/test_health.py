import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app


async def _client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test")


@pytest.mark.asyncio
async def test_healthz_returns_ok():
    async with await _client() as client:
        response = await client.get("/api/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_unknown_route_is_404():
    async with await _client() as client:
        response = await client.get("/api/does-not-exist")
    assert response.status_code == 404
