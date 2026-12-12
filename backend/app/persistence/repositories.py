"""Scoped persistence queries.

Every function takes an explicit ``Session`` and explicit identifiers. Nothing here reads
ambient request state, so a missing ``workspace_id`` predicate is visible in review and in
tests rather than hidden behind a dependency.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.contracts.enums import Role
from app.persistence.models import Membership, Source, SourceGrant, User, Workspace


class UserRepository:
    @staticmethod
    def upsert_from_claims(
        session: Session,
        *,
        issuer: str,
        subject: str,
        email: str | None = None,
        display_name: str | None = None,
    ) -> User:
        """Idempotent on ``(issuer, subject)``; safe when two requests race.

        A select-then-insert would turn concurrent first logins into a unique-violation
        500. ``ON CONFLICT DO UPDATE`` keeps one row and refreshes only non-null claims.
        """
        statement = insert(User).values(
            id=uuid.uuid4(),
            issuer=issuer,
            subject=subject,
            email=email,
            display_name=display_name,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[User.issuer, User.subject],
            set_={
                "email": func.coalesce(statement.excluded.email, User.email),
                "display_name": func.coalesce(
                    statement.excluded.display_name, User.display_name
                ),
            },
        ).returning(User)
        return session.scalars(statement).one()


class MembershipRepository:
    @staticmethod
    def list_for_user(
        session: Session, user_id: uuid.UUID
    ) -> list[tuple[Membership, Workspace]]:
        rows = session.execute(
            select(Membership, Workspace)
            .join(Workspace, Workspace.id == Membership.workspace_id)
            .where(Membership.user_id == user_id)
            .order_by(Workspace.created_at, Workspace.id)
        ).all()
        return [(row[0], row[1]) for row in rows]

    @staticmethod
    def get_role(session: Session, workspace_id: uuid.UUID, user_id: uuid.UUID) -> Role | None:
        role = session.scalar(
            select(Membership.role).where(
                Membership.workspace_id == workspace_id, Membership.user_id == user_id
            )
        )
        return Role(role) if role else None


class SourceRepository:
    @staticmethod
    def _authorized_query(workspace_id: uuid.UUID, user_id: uuid.UUID):
        return (
            select(Source)
            .join(
                SourceGrant,
                (SourceGrant.source_id == Source.id)
                & (SourceGrant.workspace_id == Source.workspace_id),
            )
            .where(
                Source.workspace_id == workspace_id,
                Source.active.is_(True),
                SourceGrant.grant_epoch == Source.grant_epoch,
                (
                    (SourceGrant.subject_kind == "workspace")
                    | (
                        (SourceGrant.subject_kind == "user")
                        & (SourceGrant.subject_id == user_id)
                    )
                ),
            )
        )

    @classmethod
    def list_authorized(
        cls, session: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID
    ) -> list[Source]:
        rows = session.scalars(
            cls._authorized_query(workspace_id, user_id).order_by(Source.alias)
        ).all()
        return list(rows)

    @classmethod
    def get_authorized(
        cls,
        session: Session,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        source_id: uuid.UUID,
    ) -> Source | None:
        return session.scalar(
            cls._authorized_query(workspace_id, user_id).where(Source.id == source_id)
        )

    @staticmethod
    def bump_grant_epoch(session: Session, *, source_id: uuid.UUID, workspace_id: uuid.UUID) -> int:
        """Invalidate every existing grant row by advancing the source epoch."""
        new_epoch = session.scalar(
            update(Source)
            .where(Source.id == source_id, Source.workspace_id == workspace_id)
            .values(grant_epoch=Source.grant_epoch + 1)
            .returning(Source.grant_epoch)
        )
        if new_epoch is None:
            raise LookupError("source not found")
        return int(new_epoch)

    @staticmethod
    def deactivate(session: Session, *, source_id: uuid.UUID, workspace_id: uuid.UUID) -> None:
        session.execute(
            update(Source)
            .where(Source.id == source_id, Source.workspace_id == workspace_id)
            .values(active=False)
        )


def utcnow() -> datetime:
    return datetime.now(tz=timezone.utc)
