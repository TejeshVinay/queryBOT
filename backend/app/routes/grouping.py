"""Draft, validate, execute and review grouping rules."""
from __future__ import annotations

import time
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app import grouping
from app.auth import get_scope
from app.connectors.registry import ConnectorRegistry
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_session

router = APIRouter(tags=["grouping"])


class RuleDecision(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool | None = None
    action: Literal["approve", "reject", "request_revision"] | None = None
    reason: grouping.Reason


class MemberRemoval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    group_id: UUID
    member_id: str = Field(min_length=1, max_length=1000)
    reason: grouping.Reason
    expected_review_events: int | None = Field(default=None, ge=0, strict=True)


class GroupDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["approve", "reject"]
    reason: grouping.Reason
    expected_review_events: int | None = Field(default=None, ge=0, strict=True)


class RunParameters(grouping.ExecutionRange):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)
    parameters: dict[grouping.ParameterName, grouping.Scalar] = Field(default_factory=dict, max_length=1)


class BatchRunInput(grouping.ExecutionRange):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=False)
    batch_id: grouping.Name
    selections: dict[UUID, dict[grouping.ParameterName, grouping.Scalar]] = Field(min_length=1, max_length=8)


class SubmitReview(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    reason: grouping.Reason
    expected_review_events: int | None = Field(default=None, ge=0, strict=True)


def _registry(request):
    settings = request.app.state.settings
    if not settings.is_local:
        raise AppError(ErrorCode.SOURCE_UNAVAILABLE, "grouping is only enabled for local fixtures")
    return ConnectorRegistry(settings), time.monotonic() + settings.query_timeout_seconds


@router.get("/sources/{source_id}/grouping-rules")
def list_rules(source_id: UUID, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    return grouping.list_rules(session, scope, source_id)


@router.get("/sources/{source_id}/grouping-permissions")
def grouping_permissions(source_id: UUID, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    return grouping.review_permissions(session, scope, source_id)


@router.put("/sources/{source_id}/grouping-review-policy")
def grouping_review_policy(source_id: UUID, body: grouping.ReviewPolicy, request: Request,
                           scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    return grouping.configure_review(session, scope, source_id, body)


@router.post("/sources/{source_id}/grouping-rules", status_code=201)
def create_rule(source_id: UUID, draft: grouping.DraftRule, request: Request,
                scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    return grouping.create_rule(session, scope, source_id, draft,
                                result_ttl_seconds=request.app.state.settings.result_ttl_seconds)


@router.post("/grouping-rules/{contract_id}/validate")
def validate_rule(contract_id: UUID, request: Request,
                  scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    registry, deadline = _registry(request)
    return grouping.validate_rule(session, registry, scope, contract_id, deadline)


@router.post("/grouping-rules/{contract_id}/decision")
def decide_rule(contract_id: UUID, body: RuleDecision, request: Request,
                scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    if (body.approved is None) == (body.action is None):
        raise AppError(ErrorCode.INVALID_ARGS, "provide one decision")
    return grouping.decide_rule(session, scope, contract_id, body.approved or body.action == "approve",
                                body.reason, revise=body.action == "request_revision")


@router.post("/grouping-rules/{contract_id}/comments")
def comment_rule(contract_id: UUID, body: SubmitReview, request: Request,
                 scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    return grouping.comment_rule(session, scope, contract_id, body.reason)


@router.post("/grouping-rules/{contract_id}/submit")
def submit_rule(contract_id: UUID, body: SubmitReview, request: Request,
                scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    return grouping.submit_rule(session, scope, contract_id, body.reason)


@router.post("/grouping-rules/{contract_id}/runs", status_code=201)
def run_rule(contract_id: UUID, request: Request, body: Annotated[RunParameters | None, Body()] = None,
             scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    registry, deadline = _registry(request)
    return grouping.grouping_page(grouping.run_rule(session, registry, scope, contract_id, deadline,
                                                     body.parameters if body else None, period=body))


@router.get("/sources/{source_id}/grouping-runs")
def list_runs(source_id: UUID, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    return grouping.list_runs(session, scope, source_id)


@router.post("/sources/{source_id}/grouping-batches")
def run_batch(source_id: UUID, body: BatchRunInput, request: Request,
              scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    registry, deadline = _registry(request)
    return grouping.run_batch(session, registry, scope, source_id, body.batch_id, body.selections, deadline, body)


@router.get("/grouping-runs/{run_id}")
def get_run(run_id: UUID, group_offset: int = Query(0, ge=0), unmatched_offset: int = Query(0, ge=0),
            scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    view = grouping.grouping_view(*grouping.get_run(session, scope, run_id))
    return grouping.grouping_page(view, group_offset=group_offset, unmatched_offset=unmatched_offset)


@router.get("/grouping-runs/{run_id}/output")
def get_output(run_id: UUID, scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    return grouping.output_records(*grouping.get_run(session, scope, run_id))


@router.get("/grouping-runs/{run_id}/groups/{group_id}/members")
def list_group_members(run_id: UUID, group_id: UUID, original: bool = False, offset: int = Query(0, ge=0),
                       limit: int = Query(100, ge=1, le=100), scope: RequestScope = Depends(get_scope),
                       session: Session = Depends(get_session)):
    return grouping.group_members(*grouping.get_run(session, scope, run_id), group_id,
                                  original=original, offset=offset, limit=limit)


@router.post("/grouping-runs/{run_id}/removals")
def remove_member(run_id: UUID, body: MemberRemoval, request: Request,
                  scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    return grouping.grouping_page(grouping.review_run(session, scope, run_id, "remove", body.reason,
                                                       body.group_id, body.member_id, body.expected_review_events))


@router.post("/grouping-runs/{run_id}/decision")
def decide_run(run_id: UUID, body: GroupDecision, request: Request,
               scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    return grouping.grouping_page(grouping.review_run(session, scope, run_id, body.action, body.reason,
                                                       expected_review_events=body.expected_review_events))


@router.post("/grouping-runs/{run_id}/submit")
def submit_group(run_id: UUID, body: SubmitReview, request: Request,
                 scope: RequestScope = Depends(get_scope), session: Session = Depends(get_session)):
    _registry(request)
    return grouping.grouping_page(grouping.review_run(session, scope, run_id, "submit", body.reason,
                                                       expected_review_events=body.expected_review_events))
