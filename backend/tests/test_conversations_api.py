import pytest
import asyncio
import json
import sqlite3
from datetime import timedelta
from threading import Event
from uuid import UUID
import yaml
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.gateway import ModelResponse, ScriptedGateway, ToolCall
from app.main import create_app
from app.db import get_engine
from app.persistence.models import InvestigationRun, Source
from app.persistence.repositories import SourceRepository, utcnow
from scripts.cleanup_expired_results import cleanup_investigation_objectives
from scripts.register_chinook import register_fixture
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_conversation_turn_is_persisted_and_private(migrated_settings, seed, monkeypatch):
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "list_sources", "{}"),)),
                               ModelResponse("You have one authorized source.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    app = create_app(settings)
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        created = await client.post("/api/conversations", json={"title": "Test"}, headers=alice)
        assert created.status_code == 201
        path = "/api/conversations/" + created.json()["id"]
        hidden = await client.post(path + "/turns", json={"message": "Read", "source_id": str(seed.source_beta)}, headers=alice)
        assert hidden.status_code == 404
        turn = await client.post(path + "/turns", json={"message": "What sources can I use?"}, headers=alice)
        assert turn.status_code == 200
        assert turn.json()["content"] == "You have one authorized source."
        restored = await client.get(path, headers=alice)
        assert [message["role"] for message in restored.json()["messages"]] == ["user", "assistant"]
        assert (await client.get(path, headers=bob)).status_code == 404
        assert (await client.post(path + "/turns", json={"message": "Read"}, headers=bob)).status_code == 404
        assert (await client.get("/api/investigations/metrics", headers=bob)).status_code == 403
        metrics = (await client.get("/api/investigations/metrics", headers=alice)).json()
        assert metrics["outcomes"]["complete"]["count"] == 1
        assert metrics["outcomes"]["complete"]["p95_ms"] > 0
        assert "You have one authorized source" not in json.dumps(metrics)


@pytest.mark.asyncio
async def test_analytical_strategy_survives_clarification(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("state", "update_investigation", json.dumps({
        "strategy": "Compare equal reporting periods", "pending_operations": ["Define period and population"]})),)),
        ModelResponse(None, (ToolCall("skill", "load_skill", json.dumps({"name": "comparative-analysis"})),)),
        ModelResponse(None, (ToolCall("clarify", "request_clarification", json.dumps({"question": "Which reporting period?"})),))])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        conversation = (await client.post("/api/conversations", headers=headers, json={"title": "Compare"})).json()["id"]
        path = f"/api/conversations/{conversation}/turns"
        first = await client.post(path, headers=headers, json={"message": "Compare the two reporting periods"})
        assert first.status_code == 200 and first.json()["content"] == "Which reporting period?"
        resumed = ScriptedGateway([ModelResponse("The period is November.")])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: resumed)
        second = await client.post(path, headers=headers, json={"message": "November"})
        assert second.status_code == 200
        context = str(resumed.requests[0][0])
        assert "Compare equal reporting periods" in context and "comparative-analysis" in context
        assert "pending_clarification" not in second.json()["analytical_state"]


@pytest.mark.asyncio
async def test_interrupted_objective_restores_after_restart_and_can_only_be_retried_once(
    migrated_settings, seed, monkeypatch,
):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: ScriptedGateway([]))
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        created = await client.post("/api/conversations", headers=alice, json={"title": "Recovery"})
        path = "/api/conversations/" + created.json()["id"]
        original = await client.post(path + "/turns/stream", headers=alice, json={"message": "Resume this objective"})
        original_id = original.headers["x-run-id"]
        assert "error" in original.text
    with Session(get_engine(settings)) as session:
        original = session.get(InvestigationRun, UUID(original_id))
        original.status = "running"
        original.deadline = utcnow() - timedelta(seconds=1)
        session.commit()
    resumed = ScriptedGateway([ModelResponse("Recovered.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: resumed)
    endpoint = f"/api/investigations/{original_id}/retry"
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as restarted:
        saved = (await restarted.get(path, headers=alice)).json()
        assert saved["active_run_id"] is None and saved["retry_run_id"] == original_id and saved["messages"] == []
        assert (await restarted.post(endpoint, headers=bob)).status_code == 404
        response = await restarted.post(endpoint, headers=alice)
        assert response.status_code == 200 and response.headers["x-run-id"] != original_id
        assert resumed.requests[0][0][-1]["content"] == "Resume this objective"
        saved = (await restarted.get(path, headers=alice)).json()
        assert saved["retry_run_id"] is None and saved["messages"][-1]["content"] == "Recovered."
        assert (await restarted.post(endpoint, headers=alice)).status_code == 409
    with Session(get_engine(settings)) as session:
        assert session.get(InvestigationRun, UUID(original_id)).request_payload is None
        completed = session.get(InvestigationRun, UUID(response.headers["x-run-id"]))
        assert completed.status == "complete" and completed.request_payload is None
        completed.started_at = utcnow() - timedelta(seconds=settings.result_ttl_seconds + 10)
        completed.deadline = completed.started_at + timedelta(seconds=5)
        completed.status = "failed"
        completed.request_payload = {"body": {"message": "Expired objective"}, "focus": []}
        session.commit()
    assert cleanup_investigation_objectives(settings, apply=False, limit=1) == 1
    assert cleanup_investigation_objectives(settings, apply=True, limit=1) == 1
    assert cleanup_investigation_objectives(settings, apply=False, limit=1) == 0


@pytest.mark.asyncio
async def test_recovery_reuses_sql_and_discoveries_across_conversations(migrated_settings, seed, tmp_path, monkeypatch):
    from app.agent import database_tools as module
    from app.agent.discoveries import search_discoveries
    from app.contracts.enums import AuthKind, Role
    from app.contracts.scope import RequestScope
    from app.persistence.models import QueryArtifact

    data = tmp_path / "events.sqlite"
    with sqlite3.connect(data) as db:
        db.executescript("CREATE TABLE events (category TEXT); INSERT INTO events VALUES ('A'), ('A'), ('B');")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {"kind": "sqlite",
        "database_path": str(data), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config),
        "openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
    counts = []
    original = module.execute_scoped_query
    def execute(*args, **kwargs):
        counts.append(args[4].sql)
        return original(*args, **kwargs)
    monkeypatch.setattr(module, "execute_scoped_query", execute)
    source = str(seed.source_active)
    arguments = json.dumps({"source_id": source, "table": "events", "column": "category"})
    failing = ScriptedGateway([ModelResponse(None, (ToolCall("values", "get_column_values", arguments),))])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: failing)
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        conversation = (await client.post("/api/conversations", headers=alice, json={"title": "First"})).json()["id"]
        path = f"/api/conversations/{conversation}"
        failed = await client.post(path + "/turns/stream", headers=alice,
                                   json={"message": "Investigate categories", "source_id": source})
        run_id = UUID(failed.headers["x-run-id"])
        assert "error" in failed.text and len(counts) == 1
        assert (await client.get(path, headers=alice)).json()["artifact_ids"] == []
        with Session(get_engine(settings)) as session:
            snapshot = session.get(InvestigationRun, run_id).checkpoint
            assert snapshot["state"]["source_used"] == 1
            artifact = snapshot["queries"][0]["id"]
        state = (await client.get(f"/api/investigations/{run_id}/state", headers=alice)).json()
        assert state["recoverable_query_count"] == 1 and state["status"] == "failed"
        bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
        assert (await client.get(f"/api/investigations/{run_id}/state", headers=bob)).status_code == 404
        assert (await client.get(f"/api/artifacts/{artifact}", headers=alice)).status_code == 404
    resumed = ScriptedGateway([ModelResponse("A occurs twice, B once.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: resumed)
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        response = await client.post(f"/api/investigations/{run_id}/retry", headers=alice)
        assert "A occurs twice" in response.text and "investigation_resumed" in response.text
        assert len(counts) == 1
        evidence = (await client.get(f"/api/artifacts/{artifact}", headers=alice)).json()
        with sqlite3.connect(data) as db:
            reference = db.execute("SELECT category, count(*) FROM events GROUP BY category ORDER BY count(*) DESC, category").fetchall()
        assert evidence["rows"] == [list(row) for row in reference]
        second = (await client.post("/api/conversations", headers=alice, json={"title": "Second"})).json()["id"]
        gateway = ScriptedGateway([ModelResponse(None, (ToolCall("memory", "search_discoveries", arguments),)),
            ModelResponse(None, (ToolCall("inspect", "inspect_prior_evidence", json.dumps({"artifact_id": artifact})),)),
            ModelResponse("Reused earlier categories.")])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
        turn = await client.post(f"/api/conversations/{second}/turns", headers=alice,
                                 json={"message": "What were the event categories?", "source_id": source})
        assert turn.status_code == 200 and len(counts) == 1
        stored = json.loads(gateway.requests[1][0][-1]["content"])
        assert stored[0]["artifact_id"] == artifact and stored[0]["discovery"]["verification"] == "observed_top_values"
        assert json.loads(gateway.requests[2][0][-1]["content"])["rows"] == evidence["rows"]
        owner = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                             roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
        other = RequestScope(user_id=seed.bob, workspace_id=seed.workspace_a,
                             roles=frozenset({Role.MEMBER}), auth_kind=AuthKind.FIXTURE)
        with Session(get_engine(settings)) as session:
            assert not search_discoveries(session, other, seed.source_active, settings.result_ttl_seconds)
            saved = session.get(QueryArtifact, UUID(artifact))
            saved.created_at = utcnow() - timedelta(seconds=301)
            session.commit()
            assert not search_discoveries(session, owner, seed.source_active, settings.result_ttl_seconds)
            assert search_discoveries(session, owner, seed.source_active, settings.result_ttl_seconds,
                                       include_stale=True)[0]["freshness"] == "stale"


@pytest.mark.asyncio
async def test_turn_can_save_and_restore_query_artifact(migrated_settings, seed, tmp_path, monkeypatch):
    path = tmp_path / "data.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE records (name TEXT)")
        db.execute("INSERT INTO records VALUES ('example')")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {"kind": "sqlite",
        "database_path": str(path), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config),
        "openrouter_api_key": SecretStr("test"), "openrouter_model": "test", "python_sandbox_image": "fixture"})
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "execute_sql", json.dumps({
        "source_id": str(seed.source_active), "sql": "SELECT name FROM records"})),)), ModelResponse("Found example.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        created = await client.post("/api/conversations", json={"title": "Query"}, headers=headers)
        url = "/api/conversations/" + created.json()["id"]
        turn = await client.post(url + "/turns/stream", json={"message": "Find records"}, headers=headers)
        assert turn.status_code == 200
        assert turn.headers["content-type"].startswith("text/event-stream")
        events = [json.loads(line.removeprefix("data: ")) for line in turn.text.splitlines()
                  if line.startswith("data: ")]
        assert any(event["type"] == "tool_started" and event["name"] == "execute_sql" for event in events)
        assert events[-1]["type"] == "complete" and events[-1]["result"]["content"] == "Found example."
        run_url = "/api/investigations/" + turn.headers["x-run-id"]
        terminal_id = next(line.removeprefix("id: ") for line in reversed(turn.text.splitlines()) if line.startswith("id: "))
        replay = await client.get(run_url + "/events",
            headers={**headers, "Last-Event-ID": str(int(terminal_id) - 1)})
        assert replay.text.splitlines() == [f"id: {terminal_id}", f"data: {json.dumps(events[-1])}", ""]
        assert (await client.post(run_url + "/cancel", headers=headers)).json()["status"] == "complete"
        restored = await client.get(url, headers=headers)
        ids = restored.json()["artifact_ids"]
        assert len(ids) == 1
        assert (await client.get("/api/artifacts/" + ids[0], headers=headers)).json()["rows"] == [["example"]]
        followup = ScriptedGateway([
            ModelResponse(None, (ToolCall("lookup", "search_results", json.dumps({"search": "records"})),)),
            ModelResponse(None, (ToolCall("followup", "inspect_result", json.dumps({"artifact_id": ids[0]})),)),
            ModelResponse("The earlier result contains example."),
        ])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: followup)
        response = await client.post(url + "/turns", json={"message": "What was the previous result?"}, headers=headers)
        assert response.status_code == 200
        search_result = followup.requests[1][0][-1]
        assert json.loads(search_result["content"])[0]["artifact_id"] == ids[0]
        observation = followup.requests[2][0][-1]
        assert observation["role"] == "tool" and json.loads(observation["content"])["rows"] == [["example"]]
        class ScriptedSandbox:
            def __init__(self, _image):
                pass

            def analyze(self, code, columns, rows, **_limits):
                assert code == "result = len(rows)" and columns == ["name"] and rows == [["example"]]
                return 1

        monkeypatch.setattr("app.agent.database_tools.PythonSandbox", ScriptedSandbox)
        analysis = ScriptedGateway([ModelResponse(None, (ToolCall("analyze", "run_python_analysis", json.dumps({
            "artifact_id": ids[0], "code": "result = len(rows)"})),)), ModelResponse("One saved row.")])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: analysis)
        analyzed = await client.post(url + "/turns", json={"message": "Count saved rows with Python."}, headers=headers)
        analysis_id = next(event["analysis_artifact_id"] for event in analyzed.json()["events"] if "analysis_artifact_id" in event)
        output = await client.get(f"/api/analyses/{analysis_id}", headers=headers)
        assert output.json()["input_artifact_id"] == ids[0] and output.json()["result"] == 1
        assert (await client.get(f"/api/analyses/{analysis_id}/json", headers=headers)).json() == 1
        assert (await client.get(url, headers=headers)).json()["analysis_artifact_ids"] == [analysis_id]
        bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
        assert (await client.get(f"/api/analyses/{analysis_id}", headers=bob)).status_code == 404
        failing = ScriptedGateway([ModelResponse(None, (ToolCall("query", "execute_sql", json.dumps({
            "source_id": str(seed.source_active), "sql": "SELECT name FROM records"})),))])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: failing)
        failed = await client.post(url + "/turns", json={"message": "Run again"}, headers=headers)
        assert failed.status_code == 503
        assert (await client.get(url, headers=headers)).json()["artifact_ids"] == ids
        with Session(get_engine(settings)) as session:
            SourceRepository.bump_grant_epoch(session, source_id=seed.source_active, workspace_id=seed.workspace_a)
            session.commit()
        revoked = (await client.get(url, headers=headers)).json()
        assert revoked["artifact_ids"] == revoked["analysis_artifact_ids"] == []
        assert (await client.get(f"/api/analyses/{analysis_id}", headers=headers)).status_code == 404
        assert all("Found example" not in message["content"] for message in revoked["messages"])
        replay = await client.get(run_url + "/events", headers=headers)
        assert "Found example" not in replay.text and "access to a source" in replay.text


@pytest.mark.asyncio
async def test_active_run_can_be_cancelled_by_another_request(migrated_settings, seed, monkeypatch):
    started = Event()
    release = Event()

    class BlockingGateway:
        def complete(self, messages, tools, *, timeout):
            started.set()
            release.wait(timeout=10)
            return ModelResponse("This answer must not commit.")

    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: BlockingGateway())
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        created = await client.post("/api/conversations", json={"title": "Cancel test"}, headers=alice)
        url = "/api/conversations/" + created.json()["id"]
        pending = asyncio.create_task(client.post(url + "/turns/stream", json={"message": "Search"}, headers=alice))
        try:
            assert await asyncio.to_thread(started.wait, 5)
            with Session(get_engine(settings)) as session:
                run_id = session.scalar(select(InvestigationRun.id))
            current = await client.get(url, headers=alice)
            assert current.json()["active_run_id"] == str(run_id)
            path = f"/api/investigations/{run_id}"
            assert (await client.post(path + "/cancel", headers=bob)).status_code == 404
            assert (await client.get(path + "/events", headers=bob)).status_code == 404
            assert (await client.post(path + "/cancel", headers=alice)).json()["status"] == "cancelled"
        finally:
            release.set()
        response = await asyncio.wait_for(pending, timeout=10)
        assert "CANCELLED" in response.text and "This answer" not in response.text
        restored = await client.get(url, headers=alice)
        assert restored.json()["messages"] == []


@pytest.mark.asyncio
async def test_analysis_requires_every_input_after_secondary_grant_revocation(migrated_settings, seed, tmp_path, monkeypatch):
    source_file = tmp_path / "fixture.sqlite"
    with sqlite3.connect(source_file) as connection:
        connection.execute("CREATE TABLE counts (amount INTEGER)")
        connection.execute("INSERT INTO counts VALUES (5)")
    settings = migrated_settings.model_copy(update={"source_config_path": str(tmp_path / "sources.yaml"),
        "openrouter_api_key": SecretStr("test"), "openrouter_model": "test", "python_sandbox_image": "fixture"})
    sources = [register_fixture(settings, seed.workspace_a, seed.alice, source_file, kind="sqlite",
        alias=f"ANALYTICS_{index}", display_name=f"Analytics {index}") for index in (1, 2)]
    first = ScriptedGateway([ModelResponse(None, tuple(ToolCall(str(source_id), "execute_sql", json.dumps({
        "source_id": str(source_id), "sql": "SELECT amount FROM counts"})) for source_id in sources)),
        ModelResponse("Saved two results.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: first)

    class FixtureSandbox:
        def __init__(self, _image):
            pass

        def analyze(self, _code, _columns, rows, *, datasets, **_kwargs):
            assert len(datasets) == 1
            return rows[0][0] + datasets[0]["rows"][0][0]

    monkeypatch.setattr("app.agent.database_tools.PythonSandbox", FixtureSandbox)
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        conversation = (await client.post("/api/conversations", headers=alice, json={"title": "Analysis"})).json()
        path = f"/api/conversations/{conversation['id']}"
        result = await client.post(path + "/turns", headers=alice, json={"message": "Read both fixture outputs."})
        primary, secondary = [event["artifact_id"] for event in result.json()["events"] if "artifact_id" in event]
        gateway = ScriptedGateway([ModelResponse(None, (ToolCall("analysis", "run_python_analysis", json.dumps({
            "artifact_id": primary, "additional_artifact_ids": [secondary],
            "code": "result = rows[0][0] + datasets[0]['rows'][0][0]"})),)), ModelResponse("The total is 10.")])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
        combined = (await client.post(path + "/turns", headers=alice, json={"message": "Combine the saved evidence."})).json()
        analysis_id = next(event["analysis_artifact_id"] for event in combined["events"] if "analysis_artifact_id" in event)
        analysis = f"/api/analyses/{analysis_id}"
        output = (await client.get(analysis, headers=alice)).json()
        assert output["result"] == 10 and output["input_artifact_ids"] == [primary, secondary]
        with Session(get_engine(settings)) as session:
            SourceRepository.bump_grant_epoch(session, source_id=sources[1], workspace_id=seed.workspace_a)
            session.commit()
        assert (await client.get(f"/api/artifacts/{primary}", headers=alice)).status_code == 200
        assert (await client.get(analysis, headers=alice)).status_code == 404
        assert (await client.get(path, headers=alice)).json()["analysis_artifact_ids"] == []


@pytest.mark.asyncio
async def test_turn_admission_rate_limit_applies_to_json_and_stream_routes(migrated_settings, seed, monkeypatch):
    gateway = ScriptedGateway([ModelResponse("Ready")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"),
        "openrouter_model": "test", "turns_per_user_per_minute": 1})
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        created = await client.post("/api/conversations", json={"title": "Rate test"}, headers=headers)
        path = f"/api/conversations/{created.json()['id']}/turns"
        assert (await client.post(path, json={"message": "First"}, headers=headers)).status_code == 200
        response = await client.post(path + "/stream", json={"message": "Second"}, headers=headers)
        assert response.status_code == 429 and response.json()["error"]["code"] == "RATE_LIMITED"


@pytest.mark.asyncio
async def test_workspace_admission_is_atomic_under_concurrent_requests(migrated_settings, seed, monkeypatch):
    release = Event()

    class ConcurrentGateway:
        def complete(self, messages, tools, *, timeout):
            if messages[-1]["content"] != "Independent workspace":
                assert release.wait(timeout=min(timeout, 15))
            return ModelResponse("Complete.")

    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: ConcurrentGateway())
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"),
        "openrouter_model": "test", "active_runs_per_workspace": 2})
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    beta = {**alice, "X-Workspace-Id": str(seed.workspace_b)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        async def conversation(headers):
            response = await client.post("/api/conversations", json={"title": "Concurrent"}, headers=headers)
            return "/api/conversations/" + response.json()["id"] + "/turns"

        owners = [alice, bob] * 3
        paths = await asyncio.gather(*(conversation(headers) for headers in owners))
        separate = await conversation(beta)
        pending = [asyncio.create_task(client.post(path, json={"message": "Load test"}, headers=headers))
                   for path, headers in zip(paths, owners, strict=True)]
        try:
            remaining = set(pending)
            rejected = []
            while len(rejected) < 4:
                done, remaining = await asyncio.wait(remaining, timeout=5, return_when=asyncio.FIRST_COMPLETED)
                assert done, "workspace quota did not reject competing requests"
                rejected.extend(task.result().status_code for task in done)
            assert rejected == [409] * 4
            metrics = (await client.get("/api/investigations/metrics", headers=alice)).json()
            assert metrics["outcomes"]["running"]["count"] == 2
            other = await client.post(separate, json={"message": "Independent workspace"}, headers=beta)
            assert other.status_code == 200 and other.json()["content"] == "Complete."
        finally:
            release.set()
        results = await asyncio.wait_for(asyncio.gather(*pending), timeout=10)
        assert sorted(result.status_code for result in results) == [200, 200, 409, 409, 409, 409]


@pytest.mark.asyncio
async def test_budget_exceeded_maps_to_query_cap(migrated_settings, seed, monkeypatch):
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall(f"call-{i}", "list_sources", "{}"),))
        for i in range(4)
    ])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    settings = migrated_settings.model_copy(update={
        "openrouter_api_key": SecretStr("test"),
        "openrouter_model": "test",
        "max_model_decisions": 2,
    })
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        conv = await client.post("/api/conversations", json={"title": "Budget cap"}, headers=headers)
        response = await client.post(f"/api/conversations/{conv.json()['id']}/turns",
                                     json={"message": "Loop"}, headers=headers)
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "QUERY_CAP"
