"""Private recovery snapshots. Original artifacts stay atomic with the answer."""
from datetime import datetime
import json
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.run_store import get_run
from app.contracts.errors import AppError, ErrorCode
from app.db import transaction
from app.persistence.models import AnalysisArtifact, AnalysisArtifactInput, QueryArtifact
from app.persistence.repositories import QueryArtifactRepository, SourceRepository, utcnow


def _row(item):
    return {column.name: (value.isoformat() if isinstance(value, datetime) else str(value) if isinstance(value, UUID) else value)
            for column in item.__table__.columns if (value := getattr(item, column.name)) is not None}


def _restore(model, payload):
    values = dict(payload)
    for column in model.__table__.columns:
        if column.name in values and column.type.python_type is UUID:
            values[column.name] = UUID(values[column.name])
        elif column.name in values and column.type.python_type is datetime:
            values[column.name] = datetime.fromisoformat(values[column.name])
    return model(**values)


def release_evidence(session):
    """End a speculative transaction without publishing provisional rows."""
    session.rollback()
    for key in ("evidence_restored", "checkpoint_query_ids", "checkpoint_analysis_ids"):
        session.info.pop(key, None)


def save_checkpoint(engine, session, scope, run_id, state, access, *, previous=None):
    query_ids = session.info.get("checkpoint_query_ids", set())
    analysis_ids = session.info.get("checkpoint_analysis_ids", set())
    session.flush()
    queries = [_row(session.get(QueryArtifact, item)) for item in sorted(query_ids)]
    analyses = [_row(session.get(AnalysisArtifact, item)) for item in sorted(analysis_ids)]
    inputs = [_row(item) for item in session.scalars(select(AnalysisArtifactInput).where(
        AnalysisArtifactInput.analysis_id.in_(analysis_ids)))]
    if previous:
        queries.extend(row for row in previous["queries"] if UUID(row["id"]) not in query_ids)
        analyses.extend(row for row in previous["analyses"] if UUID(row["id"]) not in analysis_ids)
        inputs.extend(row for row in previous["inputs"] if UUID(row["analysis_id"]) not in analysis_ids)
    snapshot = {"state": state, "access": access, "queries": queries, "analyses": analyses, "inputs": inputs}
    # Bound persisted recovery data independently of the model's observation budget.
    if len(json.dumps(snapshot, ensure_ascii=False).encode("utf-8")) > 64 * 1024 * 1024:
        raise AppError(ErrorCode.QUERY_CAP, "investigation recovery data exceeded its storage limit")
    # The snapshot is private to the run owner, with the same retention as its objective.
    with Session(engine) as writer, transaction(writer):
        run = get_run(writer, scope, run_id, lock=True)
        if run.status == "running" and run.deadline > utcnow():
            run.checkpoint = snapshot
        else:
            raise AppError(ErrorCode.CANCELLED, "investigation stopped during checkpoint")
    return snapshot


def committed_checkpoint_dependencies(snapshot):
    """Provisional rows are checked only after they are restored transactionally."""
    staged = {("query_evidence", row["id"]) for row in snapshot.get("queries", [])}
    staged.update(("analysis_evidence", row["id"]) for row in snapshot.get("analyses", []))
    return [entry for entry in snapshot["access"] if (entry.get("kind"), entry.get("artifact_id")) not in staged]


def restore_checkpoint(session, scope, snapshot, ttl_seconds):
    if not SourceRepository.dependencies_visible(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_access=committed_checkpoint_dependencies(snapshot)):
        raise AppError(ErrorCode.CONFLICT, "checkpoint source access changed")
    query_ids = set()
    for row in snapshot["queries"]:
        if (utcnow() - datetime.fromisoformat(row["created_at"])).total_seconds() >= ttl_seconds:
            raise AppError(ErrorCode.CONFLICT, "checkpoint evidence expired")
        artifact = _restore(QueryArtifact, row)
        session.add(artifact)
        query_ids.add(artifact.id)
    session.flush()
    analysis_ids = set()
    for row in snapshot["analyses"]:
        artifact = _restore(AnalysisArtifact, row)
        session.add(artifact)
        analysis_ids.add(artifact.id)
    session.flush()
    session.add_all(_restore(AnalysisArtifactInput, row) for row in snapshot["inputs"])
    session.flush()
    if not SourceRepository.dependencies_visible(session, workspace_id=scope.workspace_id,
            user_id=scope.user_id, source_access=snapshot["access"]):
        raise AppError(ErrorCode.CONFLICT, "checkpoint evidence unavailable")
    for event in snapshot["state"]["events"]:
        if event.get("artifact_id"):
            if QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id,
                    user_id=scope.user_id, artifact_id=UUID(event["artifact_id"]), ttl_seconds=ttl_seconds) is None:
                raise AppError(ErrorCode.CONFLICT, "checkpoint evidence expired")
        if event.get("analysis_artifact_id"):
            valid = QueryArtifactRepository.analysis(scope.workspace_id, scope.user_id, ttl_seconds).where(
                AnalysisArtifact.id == UUID(event["analysis_artifact_id"]))
            if session.scalar(valid) is None:
                raise AppError(ErrorCode.CONFLICT, "checkpoint analysis evidence expired")
    for reference in snapshot["state"].get("working_state", {}).get("prior_evidence_refs", []):
        if QueryArtifactRepository.get_authorized(session, workspace_id=scope.workspace_id, user_id=scope.user_id,
                artifact_id=UUID(reference), ttl_seconds=ttl_seconds) is None:
            raise AppError(ErrorCode.CONFLICT, "prior investigation evidence expired")
    session.info["checkpoint_query_ids"] = query_ids
    session.info["checkpoint_analysis_ids"] = analysis_ids
    return snapshot["state"]
