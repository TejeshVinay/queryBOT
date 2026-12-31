"""Admission, cancellation and replay for conversation investigation runs."""
from __future__ import annotations

import time
from datetime import timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.contracts.errors import AppError, ErrorCode
from app.db import get_engine
from app.persistence.models import InvestigationEvent, InvestigationRun, Workspace
from app.persistence.repositories import SourceRepository, utcnow


def get_run(session, scope, run_id, *, lock=False):
    statement = select(InvestigationRun).where(
        InvestigationRun.id == run_id, InvestigationRun.workspace_id == scope.workspace_id,
        InvestigationRun.user_id == scope.user_id)
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    run = session.scalar(statement)
    if run is None:
        raise AppError(ErrorCode.NOT_FOUND, "investigation not found")
    return run


def latest_run(session, scope, conversation_id):
    return session.scalar(select(InvestigationRun).where(
        InvestigationRun.conversation_id == conversation_id,
        InvestigationRun.workspace_id == scope.workspace_id, InvestigationRun.user_id == scope.user_id,
    ).order_by(InvestigationRun.started_at.desc(), InvestigationRun.id.desc()).limit(1))


def can_retry(run, settings, now):
    return (run.request_payload is not None
            and run.started_at > now - timedelta(seconds=settings.result_ttl_seconds)
            and (run.status == "failed" or (run.status == "running" and run.deadline <= now)))


def admit_run(session, scope, conversation_id, settings, request_payload, *, retry_id=None):
    session.execute(select(Workspace.id).where(Workspace.id == scope.workspace_id).with_for_update())
    now = utcnow()
    checkpoint = None
    if retry_id is not None:
        previous = latest_run(session, scope, conversation_id)
        if previous is None or previous.id != retry_id or not can_retry(previous, settings, now):
            raise AppError(ErrorCode.CONFLICT, "only the most recent interrupted investigation can be retried")
        previous = get_run(session, scope, retry_id, lock=True)
        if not can_retry(previous, settings, now):
            raise AppError(ErrorCode.CONFLICT, "investigation is no longer eligible for retry")
        expire_run(session, scope, retry_id)
        checkpoint = previous.checkpoint
        if checkpoint:
            from app.agent.checkpoint import committed_checkpoint_dependencies
            if not SourceRepository.dependencies_visible(session, workspace_id=scope.workspace_id, user_id=scope.user_id,
                    source_access=committed_checkpoint_dependencies(checkpoint)):
                raise AppError(ErrorCode.CONFLICT, "source access changed since the checkpoint")
        previous.checkpoint = None
        previous.request_payload = None
    workspace_count, user_count = session.execute(select(
        func.count(), func.count().filter(InvestigationRun.user_id == scope.user_id)
    ).where(InvestigationRun.workspace_id == scope.workspace_id,
            InvestigationRun.started_at > now - timedelta(minutes=1))).one()
    if (user_count >= settings.turns_per_user_per_minute
            or workspace_count >= settings.turns_per_workspace_per_minute):
        raise AppError(ErrorCode.RATE_LIMITED, "investigation rate limit exceeded")
    active = session.scalars(select(InvestigationRun.conversation_id).where(
        InvestigationRun.workspace_id == scope.workspace_id,
        InvestigationRun.status == "running",
        InvestigationRun.deadline > now,
    ).limit(settings.active_runs_per_workspace)).all()
    if len(active) >= settings.active_runs_per_workspace or conversation_id in active:
        raise AppError(ErrorCode.CONFLICT, "another investigation is already running")
    run = InvestigationRun(workspace_id=scope.workspace_id, user_id=scope.user_id,
        conversation_id=conversation_id, status="running",
        deadline=now + timedelta(seconds=request_payload.get("budget", {}).get("seconds", settings.turn_timeout_seconds)),
        started_at=now, request_payload=request_payload,
        checkpoint=checkpoint)
    session.add(run)
    session.flush()
    return run.id


def append_event(session, run, payload):
    """Caller holds the run lock until commit."""
    previous = session.scalar(select(func.max(InvestigationEvent.sequence)).where(
        InvestigationEvent.run_id == run.id))
    sequence = 1 if previous is None else previous + 1
    session.add(InvestigationEvent(run_id=run.id, sequence=sequence, payload=payload))


def finish_run(session, run, status, payload):
    if run.status != "running":
        return False
    run.status = status
    run.finished_at = utcnow()
    run.outcome_code = payload.get("code")
    if status in {"complete", "partial", "cancelled"}:
        run.request_payload = None
        run.checkpoint = None
    append_event(session, run, payload)
    return True


def workspace_metrics(session, workspace_id, minutes):
    now = utcnow()
    since = now - timedelta(minutes=minutes)
    elapsed = 1000 * func.extract("epoch", InvestigationRun.finished_at - InvestigationRun.started_at)
    state = case(((InvestigationRun.status == "running") & (InvestigationRun.deadline <= now), "expired"),
                 else_=InvestigationRun.status)
    count = func.count()
    rows = session.execute(select(state.label("state"), count, func.avg(elapsed),
        func.percentile_cont(0.95).within_group(elapsed)).where(
            InvestigationRun.workspace_id == workspace_id, InvestigationRun.started_at >= since).group_by(state)).all()
    failures = session.execute(select(InvestigationRun.outcome_code, count).where(
        InvestigationRun.workspace_id == workspace_id, InvestigationRun.started_at >= since,
        InvestigationRun.outcome_code.is_not(None)).group_by(InvestigationRun.outcome_code)).all()
    kind = InvestigationEvent.payload["type"].as_string()
    activity = session.execute(select(
        func.count().filter(kind == "model_decision"),
        func.count().filter(kind == "tool_started"),
        func.count().filter((kind == "tool_started") & InvestigationEvent.payload["source_execution"].as_boolean()),
        func.count().filter(kind == "tool_reused"),
        func.coalesce(func.sum(InvestigationEvent.payload["usage"]["total_tokens"].as_integer()).filter(kind == "model_decision"), 0),
    ).join(InvestigationRun, InvestigationRun.id == InvestigationEvent.run_id).where(
        InvestigationRun.workspace_id == workspace_id, InvestigationRun.started_at >= since)).one()
    return {"window_minutes": minutes, "as_of": now, "outcomes": {
        name: {"count": amount, "mean_ms": round(float(mean), 1) if mean is not None else None,
               "p95_ms": round(float(p95), 1) if p95 is not None else None}
        for name, amount, mean, p95 in rows}, "error_codes": dict(failures),
        "agent_activity": dict(zip(("model_decisions", "tools_started", "source_executions", "reused_actions", "reported_tokens"), activity, strict=True))}


def expire_run(session, scope, run_id):
    run = get_run(session, scope, run_id, lock=True)
    if run.deadline <= utcnow():
        finish_run(session, run, "failed", {
            "type": "error", "code": ErrorCode.INVESTIGATION_TIMEOUT, "message": "investigation timed out",
        })


class RunCancellation:
    def __init__(self, settings, scope, run_id):
        self._engine = get_engine(settings)
        self._scope = scope
        self._run_id = run_id
        self._next_check = 0.0
        self._stopped = False

    def is_set(self):
        now = time.monotonic()
        if not self._stopped and now >= self._next_check:
            self._next_check = now + 0.25
            try:
                with Session(self._engine) as session:
                    run = get_run(session, self._scope, self._run_id)
                    self._stopped = run.status != "running" or run.deadline <= utcnow()
            except AppError:
                self._stopped = True
        return self._stopped
