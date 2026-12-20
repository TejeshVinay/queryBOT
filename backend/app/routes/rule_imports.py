"""Local grouping configuration import and history."""
from __future__ import annotations

import hashlib
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.auth import get_scope, require_data_owner
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_engine, get_session, transaction
from app.persistence.models import RuleImport
from app.rule_workbooks import example_workbook, parse_workbook

router = APIRouter(tags=["rule imports"])
_SPREADSHEET = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _scoped(scope):
    return select(RuleImport).where(RuleImport.workspace_id == scope.workspace_id, RuleImport.user_id == scope.user_id)


def _persist_import(settings, scope, digest, rules):
    with Session(get_engine(settings)) as session, transaction(session):
        result = session.scalar(insert(RuleImport).values(id=uuid4(), workspace_id=scope.workspace_id,
            user_id=scope.user_id, sha256=digest, rows=rules, row_count=len(rules))
            .on_conflict_do_nothing(index_elements=[RuleImport.workspace_id, RuleImport.user_id, RuleImport.sha256])
            .returning(RuleImport.id))
        if result is None:
            result = session.scalar(_scoped(scope).where(RuleImport.sha256 == digest).with_only_columns(RuleImport.id))
        return {"id": str(result), "row_count": len(rules)}


@router.post("/rule-imports", status_code=201)
async def import_workbook(request: Request, scope: RequestScope = Depends(get_scope)):
    require_data_owner(scope)
    settings = request.app.state.settings
    if not settings.is_local:
        raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "workbook import is only enabled for local fixtures")
    if request.headers.get("content-type") != _SPREADSHEET:
        raise AppError(ErrorCode.INVALID_ARGS, "choose an Excel .xlsx workbook", status_code=415)
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > settings.upload_max_bytes:
            raise AppError(ErrorCode.QUERY_CAP, "workbook upload limit exceeded", status_code=413)
        content.extend(chunk)
    rules = await run_in_threadpool(parse_workbook, bytes(content), settings)
    return await run_in_threadpool(_persist_import, settings, scope, hashlib.sha256(content).hexdigest(), rules)


@router.get("/rule-imports")
def list_imports(scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    entries = session.scalars(_scoped(scope).order_by(RuleImport.created_at.desc()).limit(25)).all()
    return [{"id": str(entry.id), "row_count": entry.row_count, "created_at": entry.created_at} for entry in entries]


@router.get("/rule-imports/example.xlsx")
def example_rule_workbook(scope: RequestScope = Depends(get_scope)):
    return Response(example_workbook(), media_type=_SPREADSHEET,
                    headers={"Content-Disposition": "attachment; filename=example-grouping-rules.xlsx"})


@router.get("/rule-imports/{import_id}")
def get_import(import_id: UUID, offset: int = Query(0, ge=0), limit: int = Query(25, ge=1, le=100),
               scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    entry = session.scalar(_scoped(scope).where(RuleImport.id == import_id))
    if entry is None:
        raise AppError(ErrorCode.NOT_FOUND, "rule import not found")
    return {"id": str(entry.id), "row_count": entry.row_count, "rows": entry.rows[offset:offset + limit],
            "next_offset": offset + limit if offset + limit < entry.row_count else None}
