"""Persistent bounded computation over one saved (not re-executed) query artifact."""
from __future__ import annotations

import json
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from threading import BoundedSemaphore, Event
from uuid import UUID

from sqlalchemy import JSON, case, cast, func, select
from sqlalchemy.orm import Session

from app.analytical_worker import MAX_INPUT_BYTES, WALL_SECONDS, WorkerFailure, run_worker
from app.analytical_dataset import MAX_DATASET_BYTES, MAX_DATASET_ROWS
from app.contracts.enums import AuthKind, Role
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.models import AnalysisArtifact, Membership, QueryArtifact, Source
from app.persistence.repositories import QueryArtifactRepository, SourceRepository, utcnow
from app.settings import Settings
from app.structured_analysis import ANALYSIS_OPERATIONS

RUNTIME = "querybot/structured-analysis:v1"
MAX_ROWS = 10_000
MAX_COLUMNS = 64
MAX_PARAMETERS_BYTES = 8 * 1024
MAX_WORKERS = 2
_LOCAL_SLOTS = BoundedSemaphore(MAX_WORKERS)
_LOCK_NAMESPACE = 0x5142414A
_TERMINAL = {"succeeded", "failed", "cancelled"}


def _dump(data) -> str:
    return json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def _not_found() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, "analytical job or saved query artifact not found")


class AnalyticalJobs:
    """Methods own their transactions. Invoke blocking ``run`` outside the event loop.

    The existing analysis artifact is both the job and the result. Its input FK
    inherits retention cleanup. A caller schedules a committed job by ID; if all
    executor slots are occupied it remains queued for a later call to ``run``.
    """

    def __init__(self, settings: Settings):
        self.engine = get_engine(settings)
        self.ttl = settings.result_ttl_seconds

    def _authorized(self, scope: RequestScope, conversation_id: UUID | None):
        query = QueryArtifactRepository._authorized(scope.workspace_id, scope.user_id, self.ttl)
        if conversation_id is not None:
            query = query.where(QueryArtifact.conversation_id == conversation_id)
        return query

    def _job(self, session: Session, scope: RequestScope, job_id: UUID, conversation_id: UUID | None,
             *, lock: bool = False) -> AnalysisArtifact:
        allowed = self._authorized(scope, conversation_id).with_only_columns(QueryArtifact.id)
        statement = select(AnalysisArtifact).where(AnalysisArtifact.id == job_id,
            AnalysisArtifact.runtime_image == RUNTIME, AnalysisArtifact.input_artifact_id.in_(allowed))
        if lock:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        artifact = session.scalar(statement)
        if artifact is None:
            raise _not_found()
        return artifact

    @staticmethod
    def _snapshot(job: AnalysisArtifact, data: dict) -> dict:
        public = {key: value for key, value in data.items() if key not in {"lease_expires", "parameters"}}
        return {"job_id": str(job.id), "dataset_id": str(job.input_artifact_id),
                "created_at": job.created_at.isoformat(), **public}

    @staticmethod
    def _finish(job: AnalysisArtifact, data: dict, status: str, *, error: str | None = None,
                result: dict | None = None) -> None:
        data.pop("lease_expires", None)
        data.update(status=status, finished_at=utcnow().isoformat())
        if result is not None:
            data["result"] = result
            data["analysis_id"] = str(job.id)
        if error:
            data["error"] = error
        job.output_json = _dump(data)

    @classmethod
    def _expire_lease(cls, job: AnalysisArtifact, data: dict) -> None:
        if data["status"] == "running" and datetime.fromisoformat(data["lease_expires"]) <= utcnow():
            if data.get("cancel_requested"):
                cls._finish(job, data, "cancelled")
            else:
                cls._finish(job, data, "failed", error="worker_interrupted")

    def submit(self, scope: RequestScope, artifact_id: UUID, operation: str, parameters: dict | None = None,
               *, conversation_id: UUID | None = None) -> dict:
        if not isinstance(operation, str) or operation not in ANALYSIS_OPERATIONS:
            raise AppError(ErrorCode.INVALID_ARGS, "invalid analytical operation")
        if parameters is None:
            parameters = {}
        try:
            if not isinstance(parameters, dict) or len(_dump(parameters)) > MAX_PARAMETERS_BYTES:
                raise ValueError("parameter limits")
        except (TypeError, ValueError, RecursionError) as exc:
            raise AppError(ErrorCode.INVALID_ARGS, "invalid analytical parameters") from exc
        with Session(self.engine) as session, session.begin():
            authorized = self._authorized(scope, conversation_id).where(QueryArtifact.id == artifact_id)
            source = session.execute(authorized.with_only_columns(QueryArtifact.source_id, QueryArtifact.grant_epoch,
                func.octet_length(QueryArtifact.result_json),
                cast(QueryArtifact.result_json, JSON)["dataset_manifest"]["format"].as_string())).one_or_none()
            if source is None:
                raise _not_found()
            if source[2] > (MAX_DATASET_BYTES * 2 if source[3] == "parquet" else MAX_INPUT_BYTES):
                raise AppError(ErrorCode.QUERY_CAP, "saved query artifact exceeds analytical input limit")
            data = {"status": "queued", "operation": operation, "parameters": parameters,
                    "source_id": str(source[0]), "grant_epoch": source[1]}
            job = AnalysisArtifact(input_artifact_id=artifact_id, runtime_image=RUNTIME, code="", output_json=_dump(data))
            session.add(job)
            session.flush()
            return self._snapshot(job, data)

    def get(self, scope: RequestScope, job_id: UUID, *, conversation_id: UUID | None = None) -> dict:
        with Session(self.engine) as session, session.begin():
            job = self._job(session, scope, job_id, conversation_id)
            data = json.loads(job.output_json)
            if data["status"] == "running" and datetime.fromisoformat(data["lease_expires"]) <= utcnow():
                job = self._job(session, scope, job_id, conversation_id, lock=True)
                data = json.loads(job.output_json)
                self._expire_lease(job, data)
            return self._snapshot(job, data)

    def cancel(self, scope: RequestScope, job_id: UUID, *, conversation_id: UUID | None = None) -> dict:
        with Session(self.engine) as session, session.begin():
            job = self._job(session, scope, job_id, conversation_id, lock=True)
            data = json.loads(job.output_json)
            self._expire_lease(job, data)
            if data["status"] == "queued":
                self._finish(job, data, "cancelled")
            elif data["status"] == "running":
                data["cancel_requested"] = True
                job.output_json = _dump(data)
            return self._snapshot(job, data)

    def _load(self, scope: RequestScope, dataset_id: UUID, conversation_id: UUID | None) -> tuple[dict, dict]:
        authorized = self._authorized(scope, conversation_id).where(QueryArtifact.id == dataset_id)
        size = func.octet_length(QueryArtifact.result_json)
        parquet = cast(QueryArtifact.result_json, JSON)["dataset_manifest"]["format"].as_string() == "parquet"
        bounded = case((size <= MAX_INPUT_BYTES, QueryArtifact.result_json),
                       (parquet & (size <= MAX_DATASET_BYTES * 2), QueryArtifact.result_json))
        with Session(self.engine) as session:
            item = session.execute(authorized.with_only_columns(bounded)).one_or_none()
        if item is None:
            raise WorkerFailure("access_lost")
        if item[0] is None:
            raise WorkerFailure("input_limit")
        data = json.loads(item[0])
        if not isinstance(data, dict):
            raise WorkerFailure("invalid_dataset")
        analysis = data.get("analysis")
        if isinstance(analysis, dict) and analysis.get("kind") == "execution_plan":
            raise WorkerFailure("invalid_dataset")
        if "parquet_data" in data:
            count = data.get("row_count")
            columns = data.get("columns")
            if type(count) is not int or not 0 <= count <= MAX_DATASET_ROWS or not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS:
                raise WorkerFailure("input_limit")
            return {key: data[key] for key in ("parquet_data", "dataset_manifest", "row_count", "columns")}, {
                "saved_row_count": count, "saved_byte_size": data["dataset_manifest"]["byte_size"],
                "completeness": data["dataset_manifest"]["completeness"],
                "total_matching_rows": data.get("total_matching_rows"), "count_scope": data.get("count_scope"),
                "population_size": None}
        rows, columns = data.get("rows"), data.get("columns")
        if not isinstance(rows, list) or not isinstance(columns, list) or not columns:
            raise WorkerFailure("invalid_dataset")
        if len(rows) > MAX_ROWS or len(columns) > MAX_COLUMNS:
            raise WorkerFailure("input_limit")
        if (not all(isinstance(column, str) and column for column in columns)
            or len(set(columns)) != len(columns)
            or not all(isinstance(row, list) and len(row) == len(columns) for row in rows)):
            raise WorkerFailure("invalid_dataset")
        count = data.get("total_matching_rows")
        complete = (data.get("truncated") is False and data.get("row_count") == len(rows)
                    and (count is None or count == len(rows)))
        metadata = {"saved_row_count": len(rows), "saved_byte_size": len(item[0].encode("utf-8")),
                    "completeness": "complete_query_output" if complete else "truncated_query_output",
                    "total_matching_rows": len(rows) if complete else None,
                    "count_scope": "query_output_after_sql_limits", "population_size": None}
        return {"rows": rows, "columns": columns}, metadata

    def run(self, scope: RequestScope, job_id: UUID, *, conversation_id: UUID | None = None,
            deadline: float | None = None, cancelled: Event | None = None) -> dict:
        initial = self.get(scope, job_id, conversation_id=conversation_id)
        if initial["status"] != "queued":
            return initial
        with self.worker_slot() as acquired:
            if acquired:
                return self._run(scope, job_id, conversation_id, deadline, cancelled)
        return self.get(scope, job_id, conversation_id=conversation_id)

    def dispatch_one(self, stopping: Event) -> None:
        """Advance one persisted job, reusing the normal scoped execution and claim."""
        if stopping.is_set():
            return
        active_source = SourceRepository._authorized_query(QueryArtifact.workspace_id, QueryArtifact.user_id).where(
            Source.id == QueryArtifact.source_id, Source.grant_epoch == QueryArtifact.grant_epoch,
        ).correlate(QueryArtifact).exists()
        statement = (select(AnalysisArtifact.id, QueryArtifact.workspace_id, QueryArtifact.user_id,
                            QueryArtifact.conversation_id, Membership.role)
            .select_from(AnalysisArtifact).join(QueryArtifact, AnalysisArtifact.input_artifact_id == QueryArtifact.id)
            .join(Membership, (Membership.workspace_id == QueryArtifact.workspace_id) & (Membership.user_id == QueryArtifact.user_id))
            .where(AnalysisArtifact.runtime_image == RUNTIME,
                   cast(AnalysisArtifact.output_json, JSON)["status"].as_string() == "queued",
                   QueryArtifact.created_at > utcnow() - timedelta(seconds=self.ttl), active_source)
            .order_by(AnalysisArtifact.created_at, AnalysisArtifact.id).limit(1))
        with Session(self.engine) as session:
            row = session.execute(statement).first()
        if row is not None:
            scope = RequestScope(workspace_id=row.workspace_id, user_id=row.user_id,
                                 roles=frozenset({Role(row.role)}), auth_kind=AuthKind.FIXTURE)
            try:
                self.run(scope, row.id, conversation_id=row.conversation_id, cancelled=stopping)
            except AppError as exc:
                if exc.code != ErrorCode.NOT_FOUND:
                    raise

    @contextmanager
    def worker_slot(self) -> Iterator[bool]:
        """Nonblocking shared cap; also usable for trusted staged-artifact work."""
        if not _LOCAL_SLOTS.acquire(blocking=False):
            yield False
            return
        try:
            # xact locks are automatically released on connection loss/transaction
            # end; each active run uses one dedicated guard connection.
            with self.engine.begin() as guard:
                for slot in range(MAX_WORKERS):
                    if guard.scalar(select(func.pg_try_advisory_xact_lock(_LOCK_NAMESPACE, slot))):
                        yield True
                        return
            yield False
        finally:
            _LOCAL_SLOTS.release()

    def _run(self, scope, job_id, conversation_id, deadline, cancelled) -> dict:
        started = time.monotonic()
        end = min(deadline, started + WALL_SECONDS) if deadline is not None else started + WALL_SECONDS
        with Session(self.engine) as session, session.begin():
            job = self._job(session, scope, job_id, conversation_id, lock=True)
            data = json.loads(job.output_json)
            if data["status"] != "queued":
                return self._snapshot(job, data)
            if cancelled is not None and cancelled.is_set():
                self._finish(job, data, "cancelled")
                return self._snapshot(job, data)
            if time.monotonic() >= end:
                self._finish(job, data, "failed", error="timeout")
                return self._snapshot(job, data)
            dataset_id = job.input_artifact_id
            source_id = UUID(data["source_id"])
            now = utcnow()
            data.update(status="running", started_at=now.isoformat(),
                        lease_expires=(now + timedelta(seconds=WALL_SECONDS + 10)).isoformat())
            job.output_json = _dump(data)

        def interrupted() -> str | None:
            if cancelled is not None and cancelled.is_set():
                return "cancelled"
            with Session(self.engine) as session:
                try:
                    active = self._job(session, scope, job_id, conversation_id)
                except AppError:
                    return "access_lost"
                if json.loads(active.output_json).get("cancel_requested"):
                    return "cancelled"
            return None

        result, metadata, error = None, None, None
        try:
            payload, metadata = self._load(scope, dataset_id, conversation_id)
            payload.update(operation=data["operation"], parameters=data["parameters"])
            result = run_worker(payload, deadline=end, interrupted=interrupted)
        except WorkerFailure as exc:
            error = str(exc)
        except (ValueError, TypeError, RecursionError):
            error = "invalid_dataset"
        except Exception:
            error = "worker_failed"

        visible = False
        with Session(self.engine) as session, session.begin():
            # Serialize publication against source epoch/active changes. Source
            # precedes job row in the lock order to match cascading deletions.
            session.execute(select(Source.id).where(Source.id == source_id,
                Source.workspace_id == scope.workspace_id).with_for_update(read=True))
            # Unscoped lookup ONLY for internal terminalization of our already
            # claimed row. No status or result is returned without reauthorization.
            job = session.get(AnalysisArtifact, job_id, with_for_update=True)
            if job is not None and job.runtime_image == RUNTIME:
                data = json.loads(job.output_json)
                visible = session.scalar(self._authorized(scope, conversation_id)
                    .where(QueryArtifact.id == dataset_id).with_only_columns(QueryArtifact.id)) is not None
                if data["status"] not in _TERMINAL:
                    data["duration_ms"] = max(0, int((time.monotonic() - started) * 1000))
                    if not visible or error == "access_lost":
                        self._finish(job, data, "failed", error="access_lost")
                    elif error == "cancelled" or data.get("cancel_requested") or (cancelled and cancelled.is_set()):
                        self._finish(job, data, "cancelled")
                    elif error or time.monotonic() >= end:
                        self._finish(job, data, "failed", error=error or "timeout")
                    else:
                        data["scope"] = metadata
                        self._finish(job, data, "succeeded", result=result)
        if not visible:
            raise _not_found()
        return self.get(scope, job_id, conversation_id=conversation_id)
