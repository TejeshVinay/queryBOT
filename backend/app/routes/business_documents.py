"""Business document upload, publication and reading."""
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import ValidationError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import business_documents
from app.auth import get_scope, require_data_owner
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_engine, get_session

router = APIRouter(tags=["business documents"])
_BASE = "/sources/{source_id}/business-documents"


@router.get(_BASE)
def list_documents(source_id: UUID, drafts: bool = False, scope: RequestScope = Depends(get_scope),
                   session: Session = Depends(get_session)):
    return business_documents.list_documents(session, scope, source_id, drafts)


@router.post(_BASE, status_code=201)
async def create_document(source_id: UUID, request: Request, scope: RequestScope = Depends(get_scope)):
    require_data_owner(scope)
    settings = request.app.state.settings
    limit = min(settings.upload_max_bytes, 640_000)
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > limit:
            raise AppError(ErrorCode.QUERY_CAP, "business document exceeds the upload limit", status_code=413)
        body.extend(chunk)
    try:
        draft = business_documents.DocumentDraft.model_validate_json(body)
    except ValidationError as exc:
        raise AppError(ErrorCode.INVALID_ARGS, "provide a title, provenance and bounded document text") from exc

    def persist():
        with Session(get_engine(settings)) as session:
            return business_documents.create_document(session, scope, source_id, draft)

    return await run_in_threadpool(persist)


@router.get(_BASE + "/{document_id}")
def get_document(source_id: UUID, document_id: UUID, drafts: bool = False, offset: int = Query(0, ge=0),
                 scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    return business_documents.get_document(session, scope, source_id, document_id, drafts, offset)


@router.post(_BASE + "/{document_id}/publish")
def publish_document(source_id: UUID, document_id: UUID, scope: RequestScope = Depends(get_scope),
                     session: Session = Depends(get_session)):
    return business_documents.change_status(session, scope, source_id, document_id, publish=True)


@router.post(_BASE + "/{document_id}/retire")
def retire_document(source_id: UUID, document_id: UUID, scope: RequestScope = Depends(get_scope),
                    session: Session = Depends(get_session)):
    return business_documents.change_status(session, scope, source_id, document_id, publish=False)
