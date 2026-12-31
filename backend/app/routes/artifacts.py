"""Private query evidence, scoped to its owner and current source grant."""
from __future__ import annotations

import csv
import io
import json
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy.orm import Session
from openpyxl import Workbook

from app.auth import get_scope
from app.analytical_dataset import load_result
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_session
from app.persistence.models import AnalysisArtifact, QueryArtifact
from app.persistence.repositories import QueryArtifactRepository

router = APIRouter(tags=["artifacts"])


def _authorized(session: Session, scope: RequestScope, artifact_id: UUID, ttl_seconds: int) -> QueryArtifact:
    artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
        user_id=scope.user_id, artifact_id=artifact_id, ttl_seconds=ttl_seconds)
    if artifact is None:
        raise AppError(ErrorCode.NOT_FOUND, "artifact not found")
    return artifact


@router.get("/artifacts/{artifact_id}")
def get_artifact(artifact_id: UUID, request: Request, offset: int = Query(0, ge=0),
                 limit: int | None = Query(None, ge=1),
                 scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    settings = request.app.state.settings
    artifact = _authorized(session, scope, artifact_id, settings.result_ttl_seconds)
    page_size = min(limit or settings.grid_default_limit, settings.grid_max_limit)
    result = load_result(artifact.result_json, offset=offset, limit=page_size)
    result["next_offset"] = offset + page_size if offset + page_size < result["row_count"] else None
    return {"id": str(artifact.id), "source_id": str(artifact.source_id), "sql": artifact.sql,
            **result}


def _csv_cell(value):
    if isinstance(value, str) and value.lstrip("\t\r\n ").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


@router.get("/artifacts/{artifact_id}/csv")
def export_artifact(artifact_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                    session: Session = Depends(get_session)):
    artifact = _authorized(session, scope, artifact_id, request.app.state.settings.result_ttl_seconds)
    result = load_result(artifact.result_json)
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow([_csv_cell(value) for value in result["columns"]])
    writer.writerows([_csv_cell(value) for value in row] for row in result["rows"])
    return Response(output.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": "attachment; filename=query-result.csv"})


@router.get("/artifacts/{artifact_id}/xlsx")
def export_artifact_xlsx(artifact_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                         session: Session = Depends(get_session)):
    artifact = _authorized(session, scope, artifact_id, request.app.state.settings.result_ttl_seconds)
    result = load_result(artifact.result_json)
    workbook = Workbook(write_only=True)
    sheet = workbook.create_sheet("Results")
    # Prefix spreadsheet formulas so cell content is never executed on opening.
    sheet.append([_csv_cell(value) for value in result["columns"]])
    for row in result["rows"]:
        sheet.append([_csv_cell(value) for value in row])
    output = io.BytesIO()
    workbook.save(output)
    return Response(output.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": "attachment; filename=query-result.xlsx"})


def _analysis(session, scope, artifact_id, ttl):
    statement = QueryArtifactRepository.analysis(scope.workspace_id, scope.user_id, ttl).where(
        AnalysisArtifact.id == artifact_id)
    artifact = session.scalar(statement)
    if artifact is None:
        raise AppError(ErrorCode.NOT_FOUND, "analysis artifact not found")
    return artifact


@router.get("/analyses/{artifact_id}")
def get_analysis(artifact_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                 session: Session = Depends(get_session)):
    artifact = _analysis(session, scope, artifact_id, request.app.state.settings.result_ttl_seconds)
    return {"id": str(artifact.id), "input_artifact_id": str(artifact.input_artifact_id),
            "input_artifact_ids": [str(item) for item in QueryArtifactRepository.analysis_input_ids(session, artifact)],
            "code": artifact.code, "runtime_image": artifact.runtime_image, "result": json.loads(artifact.output_json)}


@router.get("/analyses/{artifact_id}/json")
def export_analysis(artifact_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                    session: Session = Depends(get_session)):
    artifact = _analysis(session, scope, artifact_id, request.app.state.settings.result_ttl_seconds)
    return Response(artifact.output_json, media_type="application/json",
                    headers={"Content-Disposition": "attachment; filename=analysis-result.json"})
