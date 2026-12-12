"""Immutable authenticated request scope.

Built only by :mod:`app.auth`. Provider output, request bodies and client headers can never
construct or mutate this object; they can only *select* among memberships the database already
confirms.
"""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.contracts.enums import AuthKind, Role


class RequestScope(BaseModel):
    model_config = ConfigDict(frozen=True)

    user_id: UUID
    workspace_id: UUID
    roles: frozenset[Role]
    auth_kind: AuthKind
    grant_epoch: int | None = None

    def with_grant_epoch(self, grant_epoch: int) -> "RequestScope":
        return self.model_copy(update={"grant_epoch": grant_epoch})

    def has_any(self, *roles: Role) -> bool:
        return bool(self.roles.intersection(roles))
