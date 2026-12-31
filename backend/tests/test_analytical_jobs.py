import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Event
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.contracts.enums import AuthKind, Role
from app.contracts.errors import AppError, ErrorCode
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.models import AnalysisArtifact, QueryArtifact
from app.persistence.repositories import SourceRepository, utcnow


@pytest.fixture
def sample(migrated_settings, seed):
    from app.analytical_jobs import AnalyticalJobs

    engine = get_engine(migrated_settings)
    with Session(engine) as session, session.begin():
        query = QueryArtifact(workspace_id=seed.workspace_a, user_id=seed.alice, source_id=seed.source_active,
                              grant_epoch=1, sql="SELECT x FROM records", result_json=json.dumps({
                                  "columns": ["x"], "rows": [[1], [2]], "row_count": 2, "truncated": True,
                                  "total_matching_rows": None, "parameters": {"private_bind": "secret"},
                              }))
        session.add(query)
        session.flush()
        query_id = query.id

    def scope(user):
        return RequestScope(user_id=user, workspace_id=seed.workspace_a,
                            roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)

    return AnalyticalJobs(migrated_settings), engine, query_id, scope(seed.alice), scope(seed.bob)


def test_queue_is_persisted_scoped_and_cancellable(sample):
    jobs, engine, query_id, alice, bob = sample
    queued = jobs.submit(alice, query_id, "profile", {})
    job_id = UUID(queued["job_id"])
    assert queued["status"] == "queued"
    with Session(engine) as session:
        record = session.get(AnalysisArtifact, job_id)
        assert record.input_artifact_id == query_id
        assert record.code == ""
    for action in (jobs.get, jobs.cancel, jobs.run):
        with pytest.raises(AppError) as error:
            action(bob, job_id)
        assert error.value.code == ErrorCode.NOT_FOUND
    with pytest.raises(AppError) as error:
        jobs.get(alice, job_id, conversation_id=uuid4())
    assert error.value.code == ErrorCode.NOT_FOUND
    assert jobs.cancel(alice, job_id)["status"] == "cancelled"
    assert jobs.run(alice, job_id)["status"] == "cancelled"


def test_parquet_snapshot_preserves_types_and_runs_through_committed_job(sample):
    from app.analytical_dataset import load_result, pack_dataset
    from app.analytical_worker import SUPPORTED_PLATFORMS

    if sys.platform not in SUPPORTED_PLATFORMS:
        pytest.skip("controlled worker not supported")
    jobs, engine, query_id, alice, bob = sample
    rows = [[1, "001"], [2, 1], [3, None], [4, True]]
    payload = pack_dataset({"columns": ["x", "category"], "rows": rows, "row_count": len(rows),
                            "truncated": False, "total_matching_rows": len(rows)})
    serialized = json.dumps(payload)
    assert "rows" not in payload and load_result(serialized)["rows"] == rows
    with Session(engine) as session, session.begin():
        session.get(QueryArtifact, query_id).result_json = serialized
    with pytest.raises(AppError):
        jobs.submit(bob, query_id, "profile")
    job_id = UUID(jobs.submit(alice, query_id, "profile")["job_id"])
    result = jobs.run(alice, job_id)
    assert result["status"] == "succeeded"
    assert result["scope"]["saved_row_count"] == 4
    assert result["result"]["columns"]["category"]["cardinality"] == 3


def test_expired_artifact_is_not_submittable_or_readable(sample):
    jobs, engine, query_id, alice, _ = sample
    job_id = UUID(jobs.submit(alice, query_id, "profile", {})["job_id"])
    with Session(engine) as session, session.begin():
        session.get(QueryArtifact, query_id).created_at = utcnow() - timedelta(days=365)
    for action in (lambda: jobs.submit(alice, query_id, "profile", {}),
                   lambda: jobs.get(alice, job_id), lambda: jobs.run(alice, job_id)):
        with pytest.raises(AppError) as error:
            action()
        assert error.value.code == ErrorCode.NOT_FOUND


def test_dispatcher_completes_durable_job_without_model_poll(sample):
    from app.analytical_worker import SUPPORTED_PLATFORMS

    if sys.platform not in SUPPORTED_PLATFORMS:
        pytest.skip("controlled process not supported")
    jobs, _, query_id, alice, _ = sample
    job_id = UUID(jobs.submit(alice, query_id, "profile", {})["job_id"])
    jobs.dispatch_one(Event())
    result = jobs.get(alice, job_id)
    assert result["status"] == "succeeded"
    assert result["result"]["row_count"] == 2


def test_revocation_during_compute_discards_result(sample, monkeypatch):
    from app import analytical_jobs

    jobs, engine, query_id, alice, _ = sample
    job_id = UUID(jobs.submit(alice, query_id, "profile", {})["job_id"])

    def compute(payload, **kwargs):
        assert set(payload) == {"operation", "rows", "columns", "parameters"}
        assert payload["parameters"] == {}
        with Session(engine) as session, session.begin():
            source_id = session.get(QueryArtifact, query_id).source_id
            SourceRepository.bump_grant_epoch(session, source_id=source_id, workspace_id=alice.workspace_id)
        return {"findings": ["must not persist"]}

    monkeypatch.setattr(analytical_jobs, "run_worker", compute)
    with pytest.raises(AppError) as error:
        jobs.run(alice, job_id)
    assert error.value.code == ErrorCode.NOT_FOUND
    with Session(engine) as session:
        record = json.loads(session.get(AnalysisArtifact, job_id).output_json)
        assert record["status"] == "failed"
        assert "result" not in record


def test_running_cancellation_wins_over_worker_result(sample, monkeypatch):
    from app import analytical_jobs

    jobs, _, query_id, alice, _ = sample
    job_id = UUID(jobs.submit(alice, query_id, "profile", {})["job_id"])
    running, resume = Event(), Event()

    def compute(payload, *, interrupted, **kwargs):
        running.set()
        assert resume.wait(5)
        assert interrupted() == "cancelled"
        return {"findings": ["too late"]}

    monkeypatch.setattr(analytical_jobs, "run_worker", compute)
    with ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(jobs.run, alice, job_id)
        try:
            assert running.wait(5)
            assert jobs.get(alice, job_id)["status"] == "running"
            assert jobs.cancel(alice, job_id)["cancel_requested"] is True
        finally:
            resume.set()
        final = future.result(timeout=5)
    assert final["status"] == "cancelled"
    assert "result" not in final


@pytest.mark.skipif(sys.platform not in {"linux", "win32"}, reason="Worker requires supported resource limits")
def test_registered_operation_runs_in_subprocess_and_persists(sample):
    jobs, _, query_id, alice, _ = sample
    job_id = UUID(jobs.submit(alice, query_id, "profile", {})["job_id"])
    final = jobs.run(alice, job_id)
    assert final["status"] == "succeeded"
    assert final["scope"]["saved_row_count"] == 2
    assert final["scope"]["completeness"] == "truncated_query_output"
    assert isinstance(jobs.get(alice, job_id)["result"], dict)


def test_submit_rejects_unregistered_operation(sample):
    jobs, _, query_id, alice, _ = sample
    with pytest.raises(AppError) as error:
        jobs.submit(alice, query_id, "run_python", {})
    assert error.value.code == ErrorCode.INVALID_ARGS


def test_rejects_oversized_saved_query_before_sending_to_worker(sample, monkeypatch):
    from app import analytical_jobs

    jobs, _, query_id, alice, _ = sample
    monkeypatch.setattr(analytical_jobs, "MAX_INPUT_BYTES", 20)
    with pytest.raises(AppError) as error:
        jobs.submit(alice, query_id, "profile")
    assert error.value.code == ErrorCode.QUERY_CAP


def test_recovers_stale_running_job_without_restarting(sample):
    jobs, engine, query_id, alice, _ = sample
    job_id = UUID(jobs.submit(alice, query_id, "profile")["job_id"])
    with Session(engine) as session, session.begin():
        row = session.get(AnalysisArtifact, job_id)
        data = json.loads(row.output_json)
        data.update(status="running", lease_expires=(utcnow() - timedelta(seconds=1)).isoformat())
        row.output_json = json.dumps(data)
    final = jobs.run(alice, job_id)
    assert final["status"] == "failed"
    assert final["error"] == "worker_interrupted"


def test_saturated_worker_slots_leave_job_queued(sample):
    from sqlalchemy import func, select

    from app.analytical_jobs import MAX_WORKERS, _LOCK_NAMESPACE

    jobs, engine, query_id, alice, _ = sample
    job_id = UUID(jobs.submit(alice, query_id, "profile")["job_id"])
    # Simulate slots being held in another application process. Acquiring the
    # PostgreSQL locks directly bypasses the in-process semaphore.
    with engine.begin() as other_process:
        for slot in range(MAX_WORKERS):
            other_process.execute(select(func.pg_advisory_xact_lock(_LOCK_NAMESPACE, slot)))
        assert jobs.run(alice, job_id)["status"] == "queued"


@pytest.mark.skipif(sys.platform not in {"linux", "win32"}, reason="Worker requires supported resource limits")
def test_supervisor_reaps_cancelled_subprocess(monkeypatch):
    from app import analytical_worker

    popen = analytical_worker.subprocess.Popen
    spawned = []

    def capture(*args, **kwargs):
        assert "OPENROUTER_API_KEY" not in kwargs["env"]
        child = popen(*args, **kwargs)
        spawned.append(child)
        return child

    monkeypatch.setenv("OPENROUTER_API_KEY", "a-test-secret")
    monkeypatch.setattr(analytical_worker.subprocess, "Popen", capture)
    with pytest.raises(analytical_worker.WorkerFailure, match="^cancelled$"):
        analytical_worker.run_worker({"operation": "profile", "rows": [[1]], "columns": ["x"], "parameters": {}},
                                     deadline=time.monotonic() + 3,
                                     interrupted=lambda: "cancelled" if spawned else None)
    assert spawned[0].poll() is not None
