"""Source-scoped publication and lexical retrieval of reference text."""
import hashlib
import re
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, insert, literal_column, select

from app.auth import require_data_owner
from app.contracts.errors import AppError, ErrorCode
from app.db import transaction
from app.persistence.models import BusinessDocument, BusinessDocumentPart, Source
from app.persistence.repositories import SourceRepository, utcnow

_LANGUAGE = literal_column("'english'::regconfig")
_PART_SIZE = 1200


class DocumentDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    provenance: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=400)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150_000)]


def _scoped(scope, source_id, drafts=False):
    allowed = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == BusinessDocument.source_id, Source.grant_epoch == BusinessDocument.grant_epoch,
    ).correlate(BusinessDocument).exists()
    statement = select(BusinessDocument).where(BusinessDocument.workspace_id == scope.workspace_id,
                                               BusinessDocument.source_id == source_id, allowed)
    if drafts:
        require_data_owner(scope)
    else:
        statement = statement.where(BusinessDocument.status == "published")
    return statement


def _view(row):
    return {"id": str(row.id), "title": row.title, "provenance": row.provenance, "status": row.status,
            "sha256": row.sha256, "published_at": row.published_at}


def list_documents(session, scope, source_id, drafts):
    return [_view(row) for row in session.scalars(
        _scoped(scope, source_id, drafts).order_by(BusinessDocument.created_at.desc()).limit(50))]


def get_document(session, scope, source_id, document_id, drafts, offset):
    document = session.scalar(_scoped(scope, source_id, drafts).where(BusinessDocument.id == document_id))
    if document is None:
        raise AppError(ErrorCode.NOT_FOUND, "business document not found")
    parts = session.scalars(select(BusinessDocumentPart).where(BusinessDocumentPart.document_id == document_id,
        BusinessDocumentPart.position >= offset).order_by(BusinessDocumentPart.position).limit(11)).all()
    return {**_view(document), "parts": [{"position": part.position, "text": part.content} for part in parts[:10]],
            "next_offset": parts[10].position if len(parts) == 11 else None}


def _partition(text):
    for paragraph in re.split(r"\n\s*\n", text):
        rest = paragraph.strip()
        while len(rest) > _PART_SIZE:
            boundary = rest.rfind(" ", _PART_SIZE // 2, _PART_SIZE)
            if boundary < 0:
                boundary = _PART_SIZE
            yield rest[:boundary]
            rest = rest[boundary:].lstrip()
        if rest:
            yield rest


def create_document(session, scope, source_id, body):
    require_data_owner(scope)
    if "\x00" in body.text or "\x00" in body.title or "\x00" in body.provenance:
        raise AppError(ErrorCode.INVALID_ARGS, "business documents must contain literal text")
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id, user_id=scope.user_id,
                                                 source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        document = BusinessDocument(workspace_id=scope.workspace_id, source_id=source_id, grant_epoch=source.grant_epoch,
            title=body.title, provenance=body.provenance, status="draft", author_id=scope.user_id,
            sha256=hashlib.sha256(body.text.encode()).hexdigest())
        session.add(document)
        session.flush()
        parts = [{"document_id": document.id, "position": index, "content": part, "search_text": f"{body.title} {part}"}
                 for index, part in enumerate(_partition(body.text))]
        if len(parts) > 300:
            raise AppError(ErrorCode.QUERY_CAP, "business document has too many sections")
        session.execute(insert(BusinessDocumentPart), parts)
        return _view(document)


def change_status(session, scope, source_id, document_id, *, publish):
    require_data_owner(scope)
    with transaction(session):
        source = SourceRepository.get_authorized(session, workspace_id=scope.workspace_id, user_id=scope.user_id,
                                                 source_id=source_id, lock=True)
        if source is None:
            raise AppError(ErrorCode.NOT_FOUND, "source not found")
        document = session.scalar(_scoped(scope, source_id, True).where(BusinessDocument.id == document_id)
                                  .with_for_update(of=BusinessDocument))
        if document is None:
            raise AppError(ErrorCode.NOT_FOUND, "business document not found")
        if publish and document.status == "draft":
            document.status = "published"
            document.published_at = utcnow()
            document.published_by = scope.user_id
        elif not publish and document.status != "retired":
            document.status = "retired"
        elif publish and document.status == "retired":
            raise AppError(ErrorCode.CONFLICT, "create a new draft to republish a retired document")
        return _view(document)


def search_documents(session, scope, source_id, search, limit=5):
    needle = func.plainto_tsquery(_LANGUAGE, search)
    document = func.to_tsvector(_LANGUAGE, BusinessDocumentPart.search_text)
    statement = _scoped(scope, source_id).with_only_columns(BusinessDocument, BusinessDocumentPart).join(
        BusinessDocumentPart, BusinessDocumentPart.document_id == BusinessDocument.id
    ).where(document.bool_op("@@")(needle)).order_by(func.ts_rank_cd(document, needle).desc(),
        BusinessDocument.id, BusinessDocumentPart.position).limit(limit)
    return [{"document_id": str(item.id), "title": item.title, "provenance": item.provenance,
             "grant_epoch": item.grant_epoch, "position": part.position, "text": part.content}
            for item, part in session.execute(statement)]
