"""Private notes that the user explicitly saves, scoped by current source grants."""
from __future__ import annotations

from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select

from app.contracts.errors import AppError, ErrorCode
from app.db import transaction
from app.persistence.models import PersonalMemory, Source
from app.persistence.repositories import QueryArtifactRepository, SourceRepository, utcnow

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
Body = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2500)]


class SaveMemory(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    title: Title
    body: Body
    artifact_id: Annotated[UUID, Field(strict=False)] | None = None


def _owner(scope, source_id):
    return select(PersonalMemory).where(PersonalMemory.workspace_id == scope.workspace_id,
        PersonalMemory.user_id == scope.user_id, PersonalMemory.source_id == source_id,
        PersonalMemory.deleted_at.is_(None))


def _view(note):
    return {"id": str(note.id), "source_id": str(note.source_id), "grant_epoch": note.grant_epoch,
            "title": note.title, "body": note.body, "kind": "user_note",
            "artifact_id": str(note.artifact_id) if note.artifact_id is not None else None}


def list_memories(session, scope, source_id, query="", *, limit=20):
    authorized = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == PersonalMemory.source_id, Source.grant_epoch == PersonalMemory.grant_epoch
    ).correlate(PersonalMemory).exists()
    statement = _owner(scope, source_id).where(authorized)
    terms = query.strip().lower().split()[:8]
    searchable = func.lower(func.concat_ws(" ", PersonalMemory.title, PersonalMemory.body))
    for term in terms:
        statement = statement.where(searchable.contains(term, autoescape=True))
    return [_view(note) for note in session.scalars(statement.order_by(
        PersonalMemory.created_at.desc(), PersonalMemory.id).limit(limit))]


def save_memory(session, scope, source_id, body, *, ttl_seconds):
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        if body.artifact_id is not None:
            artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                user_id=scope.user_id, artifact_id=body.artifact_id, ttl_seconds=ttl_seconds)
            if artifact is None or artifact.source_id != source_id:
                raise AppError(ErrorCode.NOT_FOUND, "artifact not found")
        note = PersonalMemory(workspace_id=scope.workspace_id, user_id=scope.user_id, source_id=source_id,
            grant_epoch=source.grant_epoch, title=body.title, body=body.body, artifact_id=body.artifact_id)
        session.add(note)
        session.flush()
        return _view(note)


def delete_memory(session, scope, source_id, note_id):
    with transaction(session):
        note = session.scalar(_owner(scope, source_id).where(PersonalMemory.id == note_id).with_for_update())
        if note is None:
            raise AppError(ErrorCode.NOT_FOUND, "note not found")
        note.deleted_at = utcnow()
