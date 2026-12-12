import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import BaseModel

from app.contracts.errors import AppError, ErrorCode
from app.main import create_app
from app.settings import Settings


def build_app() -> "object":
    app = create_app(Settings(_env_file=None))

    class Body(BaseModel):
        n: int

    @app.post("/api/_echo")
    def echo(body: Body) -> dict[str, int]:
        return {"n": body.n}

    @app.get("/api/_boom")
    def boom() -> None:
        raise AppError(ErrorCode.NOT_FOUND, "gone")

    @app.get("/api/_crash")
    def crash() -> None:
        raise RuntimeError("secret detail should not leak")

    return app


def client(app, *, raise_app_exceptions: bool = True) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions),
        base_url="http://test",
    )


@pytest.mark.asyncio
async def test_healthz_returns_ok():
    async with client(build_app()) as http:
        response = await http.get("/api/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.asyncio
async def test_healthz_no_db():
    """Liveness must succeed even when the configured database is unreachable."""
    broken = Settings(
        _env_file=None,
        database_url="postgresql+psycopg://user:topsecret@127.0.0.1:1/querybot",
    )
    async with client(create_app(broken)) as http:
        response = await http.get("/api/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert "topsecret" not in response.text


@pytest.mark.asyncio
async def test_unknown_route_uses_envelope():
    async with client(build_app()) as http:
        response = await http.get("/api/does-not-exist")
    body = response.json()
    assert response.status_code == 404
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["request_id"] == response.headers["X-Request-Id"]


@pytest.mark.asyncio
async def test_valid_inbound_request_id_is_echoed():
    async with client(build_app()) as http:
        response = await http.get("/api/healthz", headers={"X-Request-Id": "abc-123_456"})
    assert response.headers["X-Request-Id"] == "abc-123_456"


@pytest.mark.asyncio
async def test_invalid_inbound_request_id_is_replaced():
    async with client(build_app()) as http:
        response = await http.get("/api/healthz", headers={"X-Request-Id": "short"})
    generated = response.headers["X-Request-Id"]
    assert generated != "short"
    assert len(generated) == 32


@pytest.mark.asyncio
async def test_app_error_envelope():
    async with client(build_app()) as http:
        response = await http.get("/api/_boom")
    body = response.json()
    assert response.status_code == 404
    assert body["error"]["code"] == "NOT_FOUND"
    assert body["error"]["message"] == "gone"


@pytest.mark.asyncio
async def test_validation_error_envelope_has_no_input_values():
    async with client(build_app()) as http:
        response = await http.post("/api/_echo", json={"n": "not-an-int"})
    body = response.json()
    assert response.status_code == 422
    assert body["error"]["code"] == "INVALID_ARGS"
    details = body["error"]["details"]
    assert details and details[0]["loc"][:2] == ["body", "n"]
    assert "input" not in details[0]
    assert "not-an-int" not in response.text


@pytest.mark.asyncio
async def test_unhandled_error_is_sanitized():
    async with client(build_app(), raise_app_exceptions=False) as http:
        response = await http.get("/api/_crash")
    body = response.json()
    assert response.status_code == 500
    assert body["error"]["code"] == "INTERNAL"
    assert "secret detail" not in response.text
    assert body["error"]["request_id"] == response.headers["X-Request-Id"]


@pytest.mark.asyncio
async def test_readyz_fails_without_worker_isolation_outside_local(
    settings: Settings, monkeypatch
):
    production = settings.model_copy(
        update={
            "env": "prod",
            "fixture_auth_enabled": False,
            "oidc_issuer": "https://issuer.example",
            "oidc_audience": "querybot",
            "oidc_jwks_url": "https://issuer.example/.well-known/jwks.json",
        }
    )
    monkeypatch.setattr("app.routes.health.worker_isolated", lambda _settings: False)
    async with client(create_app(production)) as http:
        response = await http.get("/api/readyz")
    assert response.status_code == 503
    body = response.json()
    assert body["status"] == "unavailable"
    assert body["worker_isolated"] is False
    assert body["db"] == "ok"
