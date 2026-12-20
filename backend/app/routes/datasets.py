"""Owner-scoped analytical CSV/XLSX imports."""
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app import managed_datasets
from app.auth import get_scope, require_data_owner
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_session

router = APIRouter(tags=["datasets"])
_FORMATS = {"text/csv": "csv", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx"}


@router.get("/datasets")
def datasets(request: Request, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    available = managed_datasets.enabled(request.app.state.settings) and any(
        role.value in {"owner", "data_owner"} for role in scope.roles)
    return {"enabled": available, "datasets": managed_datasets.list_datasets(session, scope)}


@router.post("/datasets", status_code=201)
async def upload_dataset(request: Request, name: str = Query(min_length=1, max_length=150),
                         sheet: str | None = Query(None, min_length=1, max_length=31),
                         scope: RequestScope = Depends(get_scope)):
    require_data_owner(scope)
    settings = request.app.state.settings
    if not managed_datasets.enabled(settings):
        raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "isolated file processing is unavailable")
    input_format = _FORMATS.get(request.headers.get("content-type", "").split(";", 1)[0].lower())
    if input_format is None or (input_format == "csv" and sheet is not None):
        raise AppError(ErrorCode.INVALID_ARGS, "choose a CSV file or an Excel worksheet", status_code=415)
    name = name.strip()
    if not name or any(ord(character) < 32 for character in name):
        raise AppError(ErrorCode.INVALID_ARGS, "dataset name is invalid")
    content = bytearray()
    async for chunk in request.stream():
        if len(content) + len(chunk) > settings.upload_max_bytes:
            raise AppError(ErrorCode.QUERY_CAP, "analytical upload exceeds the file size limit", status_code=413)
        content.extend(chunk)
    return await run_in_threadpool(managed_datasets.store, settings, scope, name=name, content=bytes(content),
                                   input_format=input_format, sheet=sheet)


@router.delete("/datasets/{source_id}", status_code=204)
def remove_dataset(source_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                   session: Session = Depends(get_session)):
    managed_datasets.delete_dataset(request.app.state.settings, session, scope, source_id)
    return Response(status_code=204)
