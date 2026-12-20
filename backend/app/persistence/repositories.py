"""Scoped persistence queries.

Every function takes an explicit ``Session`` and explicit identifiers. Nothing here reads
ambient request state, so a missing ``workspace_id`` predicate is visible in review and in
tests rather than hidden behind a dependency.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.contracts.enums import Role
from app.persistence.models import (
    AnalysisArtifact, AnalysisArtifactInput, Conversation, ConversationMessage, Membership, QueryArtifact, Source,
    SourceGrant, User, Workspace,
)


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
            .join(
                Membership,
                (Membership.workspace_id == Source.workspace_id)
                & (Membership.user_id == user_id),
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
        return list({row.id: row for row in rows}.values())

    @classmethod
    def dependencies_visible(cls, session: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID,
                             source_access: list[dict] | None) -> bool:
        if not source_access:
            return True
        expected = {(uuid.UUID(entry["source_id"]), entry["grant_epoch"]) for entry in source_access}
        ids = {source_id for source_id, _ in expected}
        statement = cls._authorized_query(workspace_id, user_id).where(Source.id.in_(ids)).with_only_columns(
            Source.id, Source.grant_epoch)
        actual = {(source_id, epoch) for source_id, epoch in session.execute(statement)}
        return expected.issubset(actual)

    @classmethod
    def get_authorized(
        cls,
        session: Session,
        *,
        workspace_id: uuid.UUID,
        user_id: uuid.UUID,
        source_id: uuid.UUID,
        lock: bool = False,
    ) -> Source | None:
        statement = cls._authorized_query(workspace_id, user_id).where(Source.id == source_id)
        if lock:
            statement = statement.with_for_update(of=Source).execution_options(populate_existing=True)
        return session.scalar(statement)

    @staticmethod
    def replace_column_policy(session: Session, source: Source, policy: dict[str, list[str]]) -> int:
        """Apply a policy to a locked source and carry forward its current grantees."""
        old_epoch = source.grant_epoch
        source.column_policy = policy
        source.grant_epoch += 1
        session.execute(update(SourceGrant).where(
            SourceGrant.source_id == source.id, SourceGrant.workspace_id == source.workspace_id,
            SourceGrant.grant_epoch == old_epoch,
        ).values(grant_epoch=source.grant_epoch))
        return source.grant_epoch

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


class QueryArtifactRepository:
    @staticmethod
    def _authorized(workspace_id: uuid.UUID, user_id: uuid.UUID, ttl_seconds: int):
        authorized_source = SourceRepository._authorized_query(workspace_id, user_id).where(
            Source.id == QueryArtifact.source_id,
            Source.grant_epoch == QueryArtifact.grant_epoch,
        ).exists()
        return select(QueryArtifact).where(
            QueryArtifact.workspace_id == workspace_id,
            QueryArtifact.user_id == user_id,
            QueryArtifact.created_at > utcnow() - timedelta(seconds=ttl_seconds),
            authorized_source,
        )

    @classmethod
    def get_authorized(cls, session: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID,
                       artifact_id: uuid.UUID, ttl_seconds: int) -> QueryArtifact | None:
        return session.scalar(cls._authorized(workspace_id, user_id, ttl_seconds)
                              .where(QueryArtifact.id == artifact_id))

    @classmethod
    def list_conversation(cls, session: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID,
                          conversation_id: uuid.UUID, ttl_seconds: int, limit: int = 50,
                          search: str = "", source_id: uuid.UUID | None = None) -> list[QueryArtifact]:
        items = cls._authorized(workspace_id, user_id, ttl_seconds).where(
            QueryArtifact.conversation_id == conversation_id)
        if source_id is not None:
            items = items.where(QueryArtifact.source_id == source_id)
        if search:
            query = func.plainto_tsquery("simple", search)
            document = func.to_tsvector("simple", QueryArtifact.sql)
            items = items.where(document.bool_op("@@")(query)).order_by(func.ts_rank_cd(document, query).desc())
        return list(session.scalars(items.order_by(QueryArtifact.created_at.desc(), QueryArtifact.id).limit(limit)))

    @classmethod
    def analysis(cls, workspace_id: uuid.UUID, user_id: uuid.UUID, ttl_seconds: int, *, conversation_id=None):
        inputs = cls._authorized(workspace_id, user_id, ttl_seconds).with_only_columns(QueryArtifact.id)
        if conversation_id is not None:
            inputs = inputs.where(QueryArtifact.conversation_id == conversation_id)
        inaccessible_material = select(AnalysisArtifactInput.position).where(
            AnalysisArtifactInput.analysis_id == AnalysisArtifact.id,
            AnalysisArtifactInput.artifact_id.is_(None) | AnalysisArtifactInput.artifact_id.not_in(inputs),
        ).correlate(AnalysisArtifact).exists()
        return select(AnalysisArtifact).where(AnalysisArtifact.input_artifact_id.in_(inputs), ~inaccessible_material)

    @staticmethod
    def analysis_input_ids(session, analysis) -> list[uuid.UUID]:
        return [analysis.input_artifact_id, *session.scalars(select(AnalysisArtifactInput.artifact_id).where(
            AnalysisArtifactInput.analysis_id == analysis.id).order_by(AnalysisArtifactInput.position)).all()]


class ConversationRepository:
    @staticmethod
    def get_scoped(session: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID,
                   conversation_id: uuid.UUID, lock: bool = False) -> Conversation | None:
        statement = select(Conversation).where(Conversation.id == conversation_id,
            Conversation.workspace_id == workspace_id, Conversation.user_id == user_id).join(
                Membership, (Membership.workspace_id == Conversation.workspace_id)
                & (Membership.user_id == Conversation.user_id))
        if lock:
            # Permit artifact foreign-key checks while serializing concurrent turns.
            statement = statement.with_for_update(of=Conversation, key_share=True)
        return session.scalar(statement)

    @staticmethod
    def messages(session: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID,
                 conversation_id: uuid.UUID, recent_limit: int | None = None) -> list[ConversationMessage]:
        if ConversationRepository.get_scoped(session, workspace_id=workspace_id, user_id=user_id,
                                             conversation_id=conversation_id) is None:
            raise LookupError("conversation not found")
        statement = select(ConversationMessage).where(ConversationMessage.conversation_id == conversation_id)
        if recent_limit is None:
            return list(session.scalars(statement.order_by(ConversationMessage.sequence)))
        recent = list(session.scalars(statement.order_by(ConversationMessage.sequence.desc()).limit(recent_limit)))
        return list(reversed(recent))

    @staticmethod
    def append(session: Session, *, workspace_id: uuid.UUID, user_id: uuid.UUID,
               conversation_id: uuid.UUID, messages: list[tuple[str, str]],
               assistant_source_access: list[dict] | None = None) -> None:
        """Serialize appends for this owner until the enclosing transaction commits."""
        if ConversationRepository.get_scoped(session, workspace_id=workspace_id, user_id=user_id,
                                             conversation_id=conversation_id, lock=True) is None:
            raise LookupError("conversation not found")
        last = session.scalar(select(func.max(ConversationMessage.sequence)).where(
            ConversationMessage.conversation_id == conversation_id))
        start = 0 if last is None else last + 1
        session.add_all(ConversationMessage(conversation_id=conversation_id, sequence=start + index,
                                           role=role, content=content,
                                           source_access=assistant_source_access if role == "assistant" else None)
                        for index, (role, content) in enumerate(messages))
