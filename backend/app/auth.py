"""Authentication, request scope resolution and authorization guards.

Identity verification is pluggable (:class:`TokenVerifier`). The *only* supported verifiers are
OIDC and a fixture verifier that is constructed solely when ``env`` is ``local``/``test``.
Scope is always resolved from database memberships; nothing supplied by a client or a model
can set ``user_id``/``workspace_id`` directly.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Protocol

import jwt
from fastapi import Depends, Header, Request
from jwt import PyJWKClient
from sqlalchemy.orm import Session

from app.contracts.enums import AuthKind, Role
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_session, transaction
from app.persistence.repositories import MembershipRepository, SourceRepository, UserRepository
from app.settings import Settings
from app.telemetry import log_event


class AuthError(Exception):
    """Any verification failure. Never carries token content."""


@dataclass(frozen=True)
class TokenClaims:
    issuer: str
    subject: str
    email: str | None = None
    display_name: str | None = None
    raw_exp: int | None = None


class TokenVerifier(Protocol):
    kind: AuthKind

    def verify(self, token: str) -> TokenClaims: ...


class FixtureVerifier:
    """Local/test only. Token format: ``fixture:<issuer>:<subject>``."""

    kind = AuthKind.FIXTURE
    prefix = "fixture"

    def verify(self, token: str) -> TokenClaims:
        parts = token.split(":", 2)
        if len(parts) != 3 or parts[0] != self.prefix or not parts[1] or not parts[2]:
            raise AuthError("malformed fixture token")
        return TokenClaims(issuer=parts[1], subject=parts[2])


class RejectAllVerifier:
    """Used when no verifier is configured. Fails closed."""

    kind = AuthKind.OIDC

    def verify(self, token: str) -> TokenClaims:
        raise AuthError("no token verifier configured")


class OIDCVerifier:
    kind = AuthKind.OIDC

    def __init__(
        self,
        *,
        issuer: str,
        audience: str,
        jwks_url: str,
        algorithms: list[str],
        key_resolver: "object | None" = None,
        leeway_seconds: int = 30,
    ) -> None:
        if any(algorithm.lower() == "none" for algorithm in algorithms):
            raise ValueError("the 'none' algorithm is not permitted")
        self._issuer = issuer
        self._audience = audience
        self._algorithms = list(algorithms)
        self._leeway = leeway_seconds
        self._jwks_client = PyJWKClient(jwks_url)
        self._key_resolver = key_resolver

    def _resolve_key(self, token: str):
        if self._key_resolver is not None:
            return self._key_resolver(token)  # type: ignore[operator]
        return self._jwks_client.get_signing_key_from_jwt(token).key

    def verify(self, token: str) -> TokenClaims:
        try:
            key = self._resolve_key(token)
            payload = jwt.decode(
                token,
                key,
                algorithms=self._algorithms,
                audience=self._audience,
                issuer=self._issuer,
                leeway=self._leeway,
                options={"require": ["exp", "iss", "aud", "sub"]},
            )
        except jwt.PyJWTError as exc:
            raise AuthError("token verification failed") from exc
        except Exception as exc:  # noqa: BLE001 - JWKS transport errors must fail closed
            raise AuthError("token verification failed") from exc
        return TokenClaims(
            issuer=str(payload["iss"]),
            subject=str(payload["sub"]),
            email=payload.get("email"),
            display_name=payload.get("name"),
            raw_exp=payload.get("exp"),
        )


def build_verifier(settings: Settings) -> TokenVerifier:
    if settings.is_local and settings.fixture_auth_enabled:
        return FixtureVerifier()
    if settings.oidc_issuer and settings.oidc_audience and settings.oidc_jwks_url:
        return OIDCVerifier(
            issuer=settings.oidc_issuer,
            audience=settings.oidc_audience,
            jwks_url=settings.oidc_jwks_url,
            algorithms=list(settings.oidc_algorithms),
        )
    return RejectAllVerifier()


def get_verifier(request: Request) -> TokenVerifier:
    return request.app.state.verifier


def _bearer_token(authorization: str | None) -> str:
    if not authorization:
        raise AppError(ErrorCode.UNAUTHENTICATED, "authentication required")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AppError(ErrorCode.UNAUTHENTICATED, "authentication required")
    return token.strip()


def get_scope(
    request: Request,
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_workspace_id: str | None = Header(default=None, alias="X-Workspace-Id"),
    session: Session = Depends(get_session),
    verifier: TokenVerifier = Depends(get_verifier),
) -> RequestScope:
    if (not authorization and request.app.state.settings.local_prototype and request.client
            and request.client.host in {"127.0.0.1", "::1"}):
        authorization = "Bearer fixture:fixture:demo"
    token = _bearer_token(authorization)
    try:
        claims = verifier.verify(token)
    except AuthError:
        raise AppError(ErrorCode.UNAUTHENTICATED, "invalid credentials") from None

    with transaction(session):
        user = UserRepository.upsert_from_claims(
            session,
            issuer=claims.issuer,
            subject=claims.subject,
            email=claims.email,
            display_name=claims.display_name,
        )

    memberships = MembershipRepository.list_for_user(session, user.id)
    if not memberships:
        raise AppError(ErrorCode.NOT_FOUND, "workspace not found")

    if x_workspace_id is not None:
        try:
            requested = uuid.UUID(x_workspace_id)
        except ValueError:
            raise AppError(ErrorCode.NOT_FOUND, "workspace not found") from None
        selected = next(
            (pair for pair in memberships if pair[0].workspace_id == requested), None
        )
        if selected is None:
            raise AppError(ErrorCode.NOT_FOUND, "workspace not found")
        membership = selected[0]
    else:
        if len(memberships) > 1:
            raise AppError(ErrorCode.CONFLICT, "workspace selection required")
        membership = memberships[0][0]

    scope = RequestScope(
        user_id=user.id,
        workspace_id=membership.workspace_id,
        roles=frozenset({Role(membership.role)}),
        auth_kind=verifier.kind,
    )
    request.state.auth_kind = scope.auth_kind.value
    log_event(
        "auth.scope_resolved",
        user_id=str(scope.user_id),
        workspace_id=str(scope.workspace_id),
        roles=sorted(role.value for role in scope.roles),
        auth_kind=scope.auth_kind.value,
    )
    return scope


def require_workspace_member(scope: RequestScope, *allowed: Role) -> RequestScope:
    if allowed and not scope.has_any(*allowed):
        raise AppError(ErrorCode.FORBIDDEN, "insufficient role")
    return scope


def require_data_owner(scope: RequestScope) -> RequestScope:
    return require_workspace_member(scope, Role.OWNER, Role.DATA_OWNER)


def require_source_access(
    scope: RequestScope, source_id: uuid.UUID, session: Session
) -> RequestScope:
    source = SourceRepository.get_authorized(
        session,
        workspace_id=scope.workspace_id,
        user_id=scope.user_id,
        source_id=source_id,
    )
    if source is None:
        raise AppError(ErrorCode.NOT_FOUND, "source not found")
    return scope.with_grant_epoch(source.grant_epoch)
