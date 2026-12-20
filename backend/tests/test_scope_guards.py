"""Scope-guard tests: workspace selection, source authorization and role gates.

Authentication is never overridden: every request runs the real verifier, the real
``get_scope`` dependency and the real guards against seeded PostgreSQL rows. The two
``/api/_*`` routes are test-only endpoints that exercise the guard functions through a
real request; they are added to a locally built app and are not part of the product API.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.auth import (
    get_scope,
    require_data_owner,
    require_source_access,
    require_workspace_member,
)
from app.contracts.enums import AuthKind, Role
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_engine, get_session
from app.main import create_app
from app.persistence.models import SourceGrant
from app.persistence.repositories import SourceRepository
from app.settings import Settings
from tests.support import Seed, fixture_token


def test_source_repository_rejects_user_without_workspace_membership(migrated_settings, seed):
    with Session(bind=get_engine(migrated_settings)) as session:
        assert SourceRepository.get_authorized(
            session, workspace_id=seed.workspace_a, user_id=uuid.uuid4(),
            source_id=seed.source_active,
        ) is None
        assert SourceRepository.list_authorized(
            session, workspace_id=seed.workspace_a, user_id=uuid.uuid4(),
        ) == []


def client(app) -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


def headers_for(subject: str, workspace_id: uuid.UUID | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {fixture_token(subject)}"}
    if workspace_id is not None:
        headers["X-Workspace-Id"] = str(workspace_id)
    return headers


def guarded_app(settings: Settings):
    """Real app plus two test-only routes that call the guards directly."""

    app = create_app(settings)

    @app.get("/api/_source/{source_id}")
    def read_source(
        source_id: uuid.UUID,
        scope: RequestScope = Depends(get_scope),
        session: Session = Depends(get_session),
    ) -> dict[str, int | None]:
        checked = require_source_access(scope, source_id, session)
        return {"grant_epoch": checked.grant_epoch}

    @app.post("/api/_data_owner")
    def data_owner_only(scope: RequestScope = Depends(get_scope)) -> dict[str, bool]:
        require_data_owner(scope)
        return {"ok": True}

    return app


# --- workspace selection (T-15, T-16) -------------------------------------------------


@pytest.mark.asyncio
async def test_cross_workspace_is_404(migrated_settings: Settings, seed: Seed):
    async with client(create_app(migrated_settings)) as http:
        response = await http.get("/api/me", headers=headers_for("alice", seed.workspace_c))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"
    # No existence disclosure: the foreign workspace id never appears in the body.
    assert str(seed.workspace_c) not in response.text


@pytest.mark.asyncio
async def test_multi_membership_requires_header(migrated_settings: Settings, seed: Seed):
    async with client(create_app(migrated_settings)) as http:
        ambiguous = await http.get("/api/me", headers=headers_for("alice"))
        selected = await http.get("/api/me", headers=headers_for("alice", seed.workspace_a))
    assert ambiguous.status_code == 409
    assert ambiguous.json()["error"]["code"] == "CONFLICT"
    assert selected.status_code == 200
    assert selected.json()["workspace_id"] == str(seed.workspace_a)


@pytest.mark.asyncio
async def test_user_without_membership_is_404(migrated_settings: Settings, seed: Seed):
    async with client(create_app(migrated_settings)) as http:
        response = await http.get("/api/me", headers=headers_for("nobody"))
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


# --- source authorization through a real request (T-17) -------------------------------


async def get_source(app, subject: str, workspace_id, source_id):
    async with client(app) as http:
        return await http.get(
            f"/api/_source/{source_id}", headers=headers_for(subject, workspace_id)
        )


@pytest.mark.asyncio
async def test_granted_source_is_visible(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    response = await get_source(app, "alice", seed.workspace_a, seed.source_active)
    assert response.status_code == 200
    assert response.json() == {"grant_epoch": 1}


@pytest.mark.asyncio
async def test_workspace_grant_covers_other_members(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    response = await get_source(app, "bob", seed.workspace_a, seed.source_active)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_inactive_source_is_hidden(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    response = await get_source(app, "alice", seed.workspace_a, seed.source_inactive)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "NOT_FOUND"


@pytest.mark.asyncio
async def test_revoked_source_is_hidden(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    response = await get_source(app, "alice", seed.workspace_a, seed.source_revoked)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_ungranted_source_is_hidden(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    response = await get_source(app, "alice", seed.workspace_a, seed.source_ungranted)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_other_workspace_source_is_hidden(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    response = await get_source(app, "alice", seed.workspace_a, seed.source_beta)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_source_visible_after_selecting_its_workspace(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    response = await get_source(app, "alice", seed.workspace_b, seed.source_beta)
    assert response.status_code == 200
    assert response.json() == {"grant_epoch": 1}


@pytest.mark.asyncio
async def test_unknown_source_is_404_like_a_hidden_one(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    missing = await get_source(app, "alice", seed.workspace_a, uuid.uuid4())
    hidden = await get_source(app, "alice", seed.workspace_a, seed.source_inactive)
    assert missing.status_code == hidden.status_code == 404
    assert missing.json()["error"]["message"] == hidden.json()["error"]["message"]


@pytest.mark.asyncio
async def test_source_route_requires_authentication(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    async with client(app) as http:
        response = await http.get(f"/api/_source/{seed.source_active}")
    assert response.status_code == 401


# --- role gates (T-18) ----------------------------------------------------------------


@pytest.mark.asyncio
async def test_viewer_cannot_write(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    async with client(app) as http:
        response = await http.post("/api/_data_owner", headers=headers_for("alice", seed.workspace_b))
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.asyncio
async def test_member_cannot_write(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    async with client(app) as http:
        response = await http.post("/api/_data_owner", headers=headers_for("bob", seed.workspace_a))
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_owner_can_write(migrated_settings: Settings, seed: Seed):
    app = guarded_app(migrated_settings)
    async with client(app) as http:
        response = await http.post(
            "/api/_data_owner", headers=headers_for("alice", seed.workspace_a)
        )
    assert response.status_code == 200
    assert response.json() == {"ok": True}


# --- guard units and repository invariants --------------------------------------------


def make_scope(roles: set[Role]) -> RequestScope:
    return RequestScope(
        user_id=uuid.uuid4(),
        workspace_id=uuid.uuid4(),
        roles=frozenset(roles),
        auth_kind=AuthKind.FIXTURE,
    )


def test_require_workspace_member_gate():
    scope = make_scope({Role.VIEWER})
    assert require_workspace_member(scope, Role.VIEWER, Role.OWNER) is scope
    with pytest.raises(AppError) as excinfo:
        require_workspace_member(scope, Role.OWNER)
    assert excinfo.value.code is ErrorCode.FORBIDDEN
    assert excinfo.value.status_code == 403


def test_require_data_owner_gate():
    assert require_data_owner(make_scope({Role.OWNER}))
    assert require_data_owner(make_scope({Role.DATA_OWNER}))
    for role in (Role.MEMBER, Role.VIEWER):
        with pytest.raises(AppError) as excinfo:
            require_data_owner(make_scope({role}))
        assert excinfo.value.status_code == 403


def test_epoch_bump_revokes_existing_grant(migrated_settings: Settings, seed: Seed):
    engine = get_engine(migrated_settings)
    with Session(bind=engine) as session:
        assert (
            SourceRepository.get_authorized(
                session,
                workspace_id=seed.workspace_a,
                user_id=seed.alice,
                source_id=seed.source_active,
            )
            is not None
        )
        new_epoch = SourceRepository.bump_grant_epoch(
            session, source_id=seed.source_active, workspace_id=seed.workspace_a
        )
        session.commit()
        assert new_epoch == 2
        assert (
            SourceRepository.get_authorized(
                session,
                workspace_id=seed.workspace_a,
                user_id=seed.alice,
                source_id=seed.source_active,
            )
            is None
        )


def test_list_authorized_excludes_inactive_and_revoked(migrated_settings: Settings, seed: Seed):
    engine = get_engine(migrated_settings)
    with Session(bind=engine) as session:
        aliases = [
            source.alias
            for source in SourceRepository.list_authorized(
                session, workspace_id=seed.workspace_a, user_id=seed.alice
            )
        ]
    assert aliases == ["ACTIVE_ALERT"]


def test_user_scoped_grant_is_not_visible_to_other_users(
    migrated_settings: Settings, seed: Seed
):
    engine = get_engine(migrated_settings)
    with Session(bind=engine) as session:
        session.add(
            SourceGrant(
                source_id=seed.source_ungranted,
                workspace_id=seed.workspace_a,
                subject_kind="user",
                subject_id=seed.bob,
                grant_epoch=1,
            )
        )
        session.commit()

        def aliases(user_id) -> list[str]:
            return [
                source.alias
                for source in SourceRepository.list_authorized(
                    session, workspace_id=seed.workspace_a, user_id=user_id
                )
            ]

        assert "UNGRANTED_ALERT" in aliases(seed.bob)
        assert "UNGRANTED_ALERT" not in aliases(seed.alice)


def test_source_connection_ref_is_not_a_dsn(migrated_settings: Settings, seed: Seed):
    engine = get_engine(migrated_settings)
    with Session(bind=engine) as session:
        sources = SourceRepository.list_authorized(
            session, workspace_id=seed.workspace_a, user_id=seed.alice
        )
    assert sources
    for source in sources:
        assert "://" not in source.connection_ref
