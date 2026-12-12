"""Identity endpoint used to prove scope resolution end to end."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.auth import get_scope
from app.contracts.scope import RequestScope

router = APIRouter(tags=["identity"])


@router.get("/me")
def me(scope: RequestScope = Depends(get_scope)) -> dict[str, object]:
    return {
        "user_id": str(scope.user_id),
        "workspace_id": str(scope.workspace_id),
        "roles": sorted(role.value for role in scope.roles),
        "auth_kind": scope.auth_kind.value,
    }
