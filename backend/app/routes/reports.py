"""Private saved SQL reports and deterministic datasource refresh."""
from __future__ import annotations

import json
import time
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.auth import get_scope
from app.connectors.base import QueryRequest
from app.connectors.query_service import execute_scoped_query, query_result_payload
from app.connectors.registry import ConnectorRegistry
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_session, transaction
from app.persistence.models import QueryArtifact, ReportDashboard, SavedReport, Source
from app.persistence.repositories import QueryArtifactRepository, SourceRepository

router = APIRouter(tags=["reports"])


class SaveReport(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    artifact_id: UUID


class DashboardInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]
    report_ids: list[UUID] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def distinct_reports(self):
        if len(set(self.report_ids)) != len(self.report_ids):
            raise ValueError("choose distinct saved reports")
        return self


def _scoped(scope):
    allowed_source = SourceRepository._authorized_query(scope.workspace_id, scope.user_id).where(
        Source.id == SavedReport.source_id, Source.grant_epoch == SavedReport.grant_epoch,
    ).correlate(SavedReport).exists()
    return select(SavedReport).where(SavedReport.workspace_id == scope.workspace_id, SavedReport.user_id == scope.user_id,
                                     allowed_source)


def _view(report, latest=None):
    return {"id": str(report.id), "title": report.title, "source_id": str(report.source_id),
            "artifact_id": str(latest) if latest else None}


def _available_artifacts(session, scope, settings, reports):
    inputs = QueryArtifactRepository._authorized(scope.workspace_id, scope.user_id,
        settings.result_ttl_seconds).with_only_columns(QueryArtifact.id)
    return set(session.scalars(inputs.where(QueryArtifact.id.in_(
        [item.latest_artifact_id for item in reports if item.latest_artifact_id]))))


@router.get("/reports")
def list_reports(request: Request, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    reports = list(session.scalars(_scoped(scope).order_by(SavedReport.created_at.desc()).limit(50)))
    available = _available_artifacts(session, scope, request.app.state.settings, reports)
    return [_view(report, report.latest_artifact_id if report.latest_artifact_id in available else None) for report in reports]


@router.post("/reports", status_code=201)
def save_report(body: SaveReport, request: Request, scope: RequestScope = Depends(get_scope),
                session: Session = Depends(get_session)):
    with transaction(session):
        artifact = QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, artifact_id=body.artifact_id, ttl_seconds=request.app.state.settings.result_ttl_seconds)
        if artifact is None:
            raise AppError(ErrorCode.NOT_FOUND, "query evidence not found")
        report = SavedReport(workspace_id=scope.workspace_id, user_id=scope.user_id, source_id=artifact.source_id,
            grant_epoch=artifact.grant_epoch, title=body.title, sql=artifact.sql,
            binds=json.loads(artifact.result_json).get("parameters", {}), latest_artifact_id=artifact.id)
        session.add(report)
        session.flush()
        return _view(report, artifact.id)


@router.post("/reports/{report_id}/refresh")
def refresh_report(report_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                   session: Session = Depends(get_session)):
    settings = request.app.state.settings
    with transaction(session):
        lock = int.from_bytes(scope.workspace_id.bytes[:8], "big", signed=True)
        if not session.scalar(select(func.pg_try_advisory_xact_lock(lock))):
            raise AppError(ErrorCode.CONFLICT, "another report is refreshing in this workspace")
        report = session.scalar(_scoped(scope).where(SavedReport.id == report_id).with_for_update(of=SavedReport))
        if report is None:
            raise AppError(ErrorCode.NOT_FOUND, "report not found")
        query = QueryRequest(uuid4(), report.sql, report.binds, time.monotonic() + settings.query_timeout_seconds,
                             settings.result_max_rows, settings.result_max_bytes)
        result = execute_scoped_query(ConnectorRegistry(settings), scope, session, report.source_id,
                                      query, expected_grant_epoch=report.grant_epoch)
        payload = query_result_payload(result, report.binds)
        artifact = QueryArtifact(workspace_id=scope.workspace_id, user_id=scope.user_id, source_id=report.source_id,
            grant_epoch=report.grant_epoch, sql=report.sql, result_json=json.dumps(payload, ensure_ascii=False, allow_nan=False))
        session.add(artifact)
        session.flush()
        report.latest_artifact_id = artifact.id
        return _view(report, artifact.id)


@router.delete("/reports/{report_id}", status_code=204)
def delete_report(report_id: UUID, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    with transaction(session):
        report = session.scalar(select(SavedReport).where(SavedReport.id == report_id,
            SavedReport.workspace_id == scope.workspace_id, SavedReport.user_id == scope.user_id).with_for_update())
        if report is None:
            raise AppError(ErrorCode.NOT_FOUND, "report not found")
        session.delete(report)
    return Response(status_code=204)


def _dashboards(scope):
    return select(ReportDashboard).where(ReportDashboard.workspace_id == scope.workspace_id,
                                         ReportDashboard.user_id == scope.user_id)


@router.get("/dashboards")
def list_dashboards(scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    return [{"id": str(item.id), "title": item.title} for item in session.scalars(
        _dashboards(scope).order_by(ReportDashboard.created_at.desc()).limit(50))]


@router.post("/dashboards", status_code=201)
def create_dashboard(body: DashboardInput, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    with transaction(session):
        available = set(session.scalars(_scoped(scope).with_only_columns(SavedReport.id)
                                        .where(SavedReport.id.in_(body.report_ids))))
        if len(available) != len(body.report_ids):
            raise AppError(ErrorCode.NOT_FOUND, "one or more saved reports are unavailable")
        dashboard = ReportDashboard(workspace_id=scope.workspace_id, user_id=scope.user_id,
                                    title=body.title, report_ids=[str(report_id) for report_id in body.report_ids])
        session.add(dashboard)
        session.flush()
        return {"id": str(dashboard.id), "title": dashboard.title}


@router.get("/dashboards/{dashboard_id}")
def get_dashboard(dashboard_id: UUID, request: Request, scope: RequestScope = Depends(get_scope),
                  session: Session = Depends(get_session)):
    dashboard = session.scalar(_dashboards(scope).where(ReportDashboard.id == dashboard_id))
    if dashboard is None:
        raise AppError(ErrorCode.NOT_FOUND, "dashboard not found")
    ids = [UUID(report_id) for report_id in dashboard.report_ids]
    reports = {item.id: item for item in session.scalars(_scoped(scope).where(SavedReport.id.in_(ids)))}
    latest = _available_artifacts(session, scope, request.app.state.settings, list(reports.values()))
    return {"id": str(dashboard.id), "title": dashboard.title, "reports": [
        _view(reports[report_id], reports[report_id].latest_artifact_id if reports[report_id].latest_artifact_id in latest else None)
        for report_id in ids if report_id in reports], "unavailable_reports": len(ids) - len(reports)}


@router.delete("/dashboards/{dashboard_id}", status_code=204)
def delete_dashboard(dashboard_id: UUID, scope: RequestScope = Depends(get_scope),
                     session: Session = Depends(get_session)):
    with transaction(session):
        dashboard = session.scalar(_dashboards(scope).where(ReportDashboard.id == dashboard_id).with_for_update())
        if dashboard is None:
            raise AppError(ErrorCode.NOT_FOUND, "dashboard not found")
        session.delete(dashboard)
    return Response(status_code=204)
