"""Authentication and scope resolution tests.

No dependency overrides are used for authentication: the real verifier and the real guard
chain run against seeded PostgreSQL rows.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from httpx import ASGITransport, AsyncClient

from app.auth import AuthError, FixtureVerifier, OIDCVerifier
from app.contracts.enums import AuthKind
from app.db import get_engine
from app.main import create_app
from app.persistence.models import User
from app.persistence.repositories import UserRepository
from app.settings import Settings
from tests.support import Seed, fixture_token

ISSUER = "https://issuer.example"
AUDIENCE = "querybot"
JWKS = "https://issuer.example/.well-known/jwks.json"


def client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
async def test_missing_token_is_401(seeded_app):
    async with client(seeded_app) as http:
        response = await http.get("/api/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "UNAUTHENTICATED"


@pytest.mark.asyncio
async def test_wrong_scheme_is_401(seeded_app):
    async with client(seeded_app) as http:
        response = await http.get("/api/me", headers={"Authorization": "Basic abc"})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_fixture_token_returns_scope(seeded_app, seed: Seed):
    async with client(seeded_app) as http:
        response = await http.get(
            "/api/me",
            headers={**bearer(fixture_token("alice")), "X-Workspace-Id": str(seed.workspace_a)},
        )
    assert response.status_code == 200
    body = response.json()
    assert body == {
        "user_id": str(seed.alice),
        "workspace_id": str(seed.workspace_a),
        "roles": ["owner"],
        "auth_kind": "fixture",
    }


@pytest.mark.asyncio
async def test_multi_membership_requires_header(seeded_app):
    async with client(seeded_app) as http:
        response = await http.get("/api/me", headers=bearer(fixture_token("alice")))
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"


@pytest.mark.asyncio
async def test_workspace_header_selects_membership(seeded_app, seed: Seed):
    async with client(seeded_app) as http:
        response = await http.get(
            "/api/me",
            headers={**bearer(fixture_token("alice")), "X-Workspace-Id": str(seed.workspace_b)},
        )
    assert response.status_code == 200
    assert response.json()["workspace_id"] == str(seed.workspace_b)
    assert response.json()["roles"] == ["viewer"]


@pytest.mark.asyncio
async def test_foreign_workspace_is_404(seeded_app, seed: Seed):
    async with client(seeded_app) as http:
        response = await http.get(
            "/api/me",
            headers={**bearer(fixture_token("alice")), "X-Workspace-Id": str(seed.workspace_c)},
        )
    assert response.status_code == 404
    assert str(seed.workspace_c) not in response.text


@pytest.mark.asyncio
async def test_malformed_workspace_id_is_404(seeded_app):
    async with client(seeded_app) as http:
        response = await http.get(
            "/api/me",
            headers={**bearer(fixture_token("alice")), "X-Workspace-Id": "not-a-uuid"},
        )
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_user_without_membership_is_404(seeded_app):
    async with client(seeded_app) as http:
        response = await http.get("/api/me", headers=bearer(fixture_token("carol")))
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_user_upsert_is_idempotent(seeded_app, seed: Seed):
    headers = {**bearer(fixture_token("alice")), "X-Workspace-Id": str(seed.workspace_a)}
    async with client(seeded_app) as http:
        first = await http.get("/api/me", headers=headers)
        second = await http.get("/api/me", headers=headers)
    assert first.json()["user_id"] == second.json()["user_id"] == str(seed.alice)


@pytest.mark.asyncio
async def test_production_never_accepts_fixture_tokens(migrated_settings: Settings, seed: Seed):
    production = migrated_settings.model_copy(
        update={
            "env": "prod",
            "fixture_auth_enabled": False,
            "oidc_issuer": ISSUER,
            "oidc_audience": AUDIENCE,
            "oidc_jwks_url": JWKS,
        }
    )
    app = create_app(production)
    assert isinstance(app.state.verifier, OIDCVerifier)
    async with client(app) as http:
        response = await http.get("/api/me", headers=bearer(fixture_token("alice")))
    assert response.status_code == 401


def test_fixture_verifier_rejects_malformed_tokens():
    verifier = FixtureVerifier()
    for token in ("", "fixture", "fixture:only-one", "jwt:iss:sub", "fixture::sub"):
        with pytest.raises(AuthError):
            verifier.verify(token)
    assert verifier.kind is AuthKind.FIXTURE


def test_user_upsert_survives_conflict_and_refreshes_claims(migrated_settings: Settings):
    from sqlalchemy.orm import Session

    engine = get_engine(migrated_settings)
    with Session(bind=engine) as session:
        first = UserRepository.upsert_from_claims(
            session, issuer="iss", subject="sub", email="first@example.test"
        )
        session.commit()
        # Second call takes the ON CONFLICT path rather than inserting a duplicate.
        second = UserRepository.upsert_from_claims(
            session, issuer="iss", subject="sub", email="second@example.test"
        )
        session.commit()
        third = UserRepository.upsert_from_claims(session, issuer="iss", subject="sub")
        session.commit()

        assert first.id == second.id == third.id
        assert third.email == "second@example.test"
        assert session.query(User).count() == 1


def _rsa_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _verifier(private_key) -> OIDCVerifier:
    return OIDCVerifier(
        issuer=ISSUER,
        audience=AUDIENCE,
        jwks_url=JWKS,
        algorithms=["RS256"],
        key_resolver=lambda _token: private_key.public_key(),
    )


def _claims(**overrides):
    now = datetime.now(tz=timezone.utc)
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "alice",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=5)).timestamp()),
    }
    claims.update(overrides)
    return claims


def test_oidc_accepts_valid_token():
    key = _rsa_key()
    token = jwt.encode(_claims(), key, algorithm="RS256")
    claims = _verifier(key).verify(token)
    assert claims.subject == "alice"
    assert claims.issuer == ISSUER


@pytest.mark.parametrize(
    "override",
    [
        {"exp": int((datetime.now(tz=timezone.utc) - timedelta(hours=1)).timestamp())},
        {"aud": "another-app"},
        {"iss": "https://evil.example"},
        {"exp": None},
    ],
)
def test_oidc_rejects_invalid_claims(override):
    key = _rsa_key()
    claims = _claims(**override)
    if claims.get("exp") is None:
        claims.pop("exp", None)
    token = jwt.encode(claims, key, algorithm="RS256")
    with pytest.raises(AuthError):
        _verifier(key).verify(token)


def test_oidc_rejects_unsigned_token():
    key = _rsa_key()
    token = jwt.encode(_claims(), key=None, algorithm="none")
    with pytest.raises(AuthError):
        _verifier(key).verify(token)


def test_oidc_refuses_none_algorithm_configuration():
    with pytest.raises(ValueError):
        OIDCVerifier(issuer=ISSUER, audience=AUDIENCE, jwks_url=JWKS, algorithms=["none"])


def test_oidc_rejects_wrong_signing_key():
    signing_key = _rsa_key()
    other_key = _rsa_key()
    token = jwt.encode(_claims(), signing_key, algorithm="RS256")
    with pytest.raises(AuthError):
        _verifier(other_key).verify(token)
