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
from app.persistence.models import Conversation, InvestigationRun, QueryArtifact, Source
from app.persistence.repositories import ConversationRepository, SourceRepository, utcnow
from scripts.cleanup_expired_results import cleanup_investigation_objectives
from scripts.register_chinook import register_fixture
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_hierarchy_boundary_and_continuation(migrated_settings, tmp_path, monkeypatch):
    from scripts.run_local import prepare_demo

    settings = migrated_settings.model_copy(update={"local_prototype": True, "data_root": str(tmp_path),
        "source_config_path": str(tmp_path / "sources.yaml"), "openrouter_api_key": SecretStr("test"),
        "openrouter_model": "test"})
    prepare_demo(settings)
    path = tmp_path / "edges.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE edges (parent INT, child INT, quantity INT)")
        db.executemany("INSERT INTO edges VALUES (?,?,?)", [(1, 2, 2), (1, 3, 3), (2, 4, 5), (3, 4, 7), (4, 5, 2)])
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://127.0.0.1") as client:
        source = (await client.post("/api/connections/file?kind=sqlite&name=Edges", content=path.read_bytes())).json()["id"]
        chat = (await client.post("/api/conversations", json={"title": "Parts"})).json()["id"]
        gateway = ScriptedGateway([ModelResponse(None, (ToolCall("1", "expand_hierarchy", json.dumps({
            "source_id": source, "root": 1, "levels": 1, "sql": "SELECT parent, child, quantity FROM edges"})),)),
            ModelResponse("Component 4 requires 31 units and component 5 requires 62."), ModelResponse("PASS")])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
        url = f"/api/conversations/{chat}/turns"
        first = (await client.post(url, json={"source_id": source, "message": "Expand the bill of materials for product 1."})).json()
        assert first["status"] == "partial"
        assert "2 unfinished paths" in first["content"]
        second = (await client.post(url, json={"message": "continue 2 more levels"})).json()
        assert second["status"] == "complete", second
        info = second["analytical_state"]["hierarchy"]
        assert info["cycle_count"] == info["pending_count"] == 0
        final = (await client.get("/api/analyses/" + info["analysis_id"])).json()["result"]
        assert final["rows"] == [["2", "2"], ["3", "3"], ["4", "31"], ["5", "62"]]
        saved = (await client.get(f"/api/conversations/{chat}")).json()
        assert len(saved["artifact_ids"]) == 1
        assert len(saved["analysis_artifact_ids"]) == 2


def test_hierarchy_distinguishes_cycles_from_leaves():
    from app.agent.hierarchy import expand
    from time import monotonic

    edges = [(1, 2, 1), (2, 1, 1), (2, 3, 1)]
    first = expand(edges, 1, 1, monotonic() + 5)
    assert first["cycles"] == [["1", "2", "1"]]
    assert len(first["pending_paths"]) == 1
    last = expand(edges, 1, 1, monotonic() + 5, previous=first)
    assert last["cycles"] == first["cycles"]
    assert last["pending_paths"] == []
    assert last["status"] == "partial"
    assert expand([(1, 2, 1)], 1, 1, monotonic() + 5)["status"] == "complete"


@pytest.mark.asyncio
async def test_prototype_upload_and_dictionary(migrated_settings, tmp_path):
    import sqlite3
    from scripts.run_local import prepare_demo

    settings = migrated_settings.model_copy(update={"local_prototype": True, "data_root": str(tmp_path),
                                                    "source_config_path": str(tmp_path / "sources.yaml")})
    prepare_demo(settings)
    file = tmp_path / "orders.sqlite"
    with sqlite3.connect(file) as db:
        db.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, amount REAL)")
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://127.0.0.1") as client:
        path = "/api/connections/file?kind=sqlite&name=Orders"
        assert (await client.post(path, content=b"bad file")).status_code == 422
        uploaded = await client.post(path, content=file.read_bytes())
        assert uploaded.status_code == 201
        source = uploaded.json()["id"]
        base = f"/api/sources/{source}"
        definitions = [{"table": "orders", "columns": {"amount": "Net revenue", "missing": "Invalid"}}]
        assert (await client.post(base + "/definitions", json=definitions)).status_code == 422
        assert (await client.get(base + "/semantics")).json() == []
        del definitions[0]["columns"]["missing"]
        assert (await client.post(base + "/definitions", json=definitions)).json()["published"] == 1
        assert (await client.post(base + "/definitions", json=definitions)).json()["unchanged"] == 1
        assert (await client.get(base + "/semantics")).json()[0]["definition"] == "Net revenue"


@pytest.mark.asyncio
async def test_blank_turns_are_rejected_before_admission(migrated_settings, seed, monkeypatch):
    def reject_admission(*args, **kwargs):
        pytest.fail("Blank text reached investigation admission")

    monkeypatch.setattr("app.routes.conversations._prepare_run", reject_admission)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(migrated_settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Blank prompts"})).json()["id"]
        for route in ("turns", "turns/stream"):
            for message in ("", "   ", "\t\n\u00a0"):
                response = await client.post(f"/api/conversations/{chat}/{route}", json={"message": message})
                assert response.status_code == 422
                assert response.json()["error"]["code"] == "INVALID_ARGS"
        assert (await client.get(f"/api/conversations/{chat}")).json()["messages"] == []


@pytest.mark.asyncio
@pytest.mark.parametrize("question", ["What did we discuss in the previous conversation? Verify it now.",
    "Recap the previous conversation about ALERT_STATUS. Do not run a fresh query."])
async def test_historical_turn_ignores_selected_source_and_hides_deleted_evidence(migrated_settings, seed, monkeypatch, question):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("recall", "recall_conversations", "{}"),)),
                               ModelResponse("The previous exchange discussed ALERT_STATUS.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    with Session(get_engine(settings)) as session, session.begin():
        original = Conversation(workspace_id=seed.workspace_a, user_id=seed.alice, title="Original chat")
        session.add(original)
        session.flush()
        original_id = original.id
        ConversationRepository.append(session, workspace_id=seed.workspace_a, user_id=seed.alice,
            conversation_id=original_id, messages=[("user", "Which alerts?"), ("assistant", "We checked ALERT_STATUS.")],
            assistant_source_access=[])
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=alice) as client:
        chat_id = (await client.post("/api/conversations", json={"title": "Recall"})).json()["id"]
        path = f"/api/conversations/{chat_id}"
        turn = await client.post(path + "/turns", json={"message": question,
                                                        "source_id": str(seed.source_revoked)})
        assert turn.status_code == 200, turn.text
        assert turn.json()["status"] == "complete"
        evidence = json.loads(gateway.requests[1][0][-1]["content"])
        assert evidence[0]["assistant"] == "We checked ALERT_STATUS."
        assert [schema["function"]["name"] for schema in gateway.requests[0][1]] == ["recall_conversations"]
        assert turn.json()["historical_references"][0]["conversation_id"] == str(original_id)
        restored = (await client.get(path)).json()
        assert restored["messages"][-1]["historical_references"] == turn.json()["historical_references"]
        original = (await client.get(f"/api/conversations/{original_id}")).json()
        assert original["messages"][-1]["sequence"] == turn.json()["historical_references"][0]["assistant_sequence"]
        with Session(get_engine(settings)) as session, session.begin():
            session.delete(session.get(Conversation, original_id))
        restored = (await client.get(path)).json()
        assert "ALERT_STATUS" not in restored["messages"][-1]["content"]
        assert not restored["messages"][-1].get("historical_references")
        run_id = turn.json()["analytical_state"]["investigation_id"]
        streamed = await client.get(f"/api/investigations/{run_id}/events")
        assert "ALERT_STATUS" not in streamed.text


@pytest.mark.asyncio
async def test_recall_equivalent_searches_finish_with_no_match_not_incomplete(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("first", "recall_conversations", '{"query":"Missing topic"}'),)),
        ModelResponse(None, (ToolCall("duplicate", "recall_conversations", '{"query":"missing   TOPIC","limit":3}'),)),
    ])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *a, **kw: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Recall"})).json()["id"]
        result = await client.post(f"/api/conversations/{chat}/turns", json={"message": "Recall the missing topic."})
    assert result.status_code == 200, result.text
    assert "could not find" in result.json()["content"].lower()
    assert [e["type"] for e in result.json()["events"]].count("recall_search") == 1


@pytest.mark.asyncio
async def test_recall_timeout_does_not_claim_no_matching_exchange(migrated_settings, seed, monkeypatch):
    from app.agent.recall import RecallBudgetExceeded

    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("recall", "recall_conversations", '{"query":"topic"}'),)),
                               ModelResponse("No matching exchange exists.")])
    def timeout(*args, **kwargs):
        raise RecallBudgetExceeded
    monkeypatch.setattr("app.agent.recall.search_exchanges", timeout)
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *a, **kw: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Recall"})).json()["id"]
        result = await client.post(f"/api/conversations/{chat}/turns", json={"message": "Recall the prior topic."})
    assert result.status_code == 200, result.text
    assert "could not complete" in result.json()["content"].lower()
    assert result.json()["historical_references"] == []


@pytest.mark.asyncio
async def test_recall_failed_refinement_cannot_be_reported_as_clean_miss(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("first", "recall_conversations", '{"query":"vendor bills"}'),)),
                               ModelResponse(None, (ToolCall("second", "recall_conversations", '{"query":"supplier invoices"}'),)),
                               ModelResponse("No matching exchange exists.")])
    def search(session, scope, current_id, args, **kwargs):
        if args.query == 'supplier invoices':
            raise RuntimeError('simulated unavailable search')
        return []
    monkeypatch.setattr("app.agent.recall.search_exchanges", search)
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *a, **kw: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Recall"})).json()["id"]
        response = await client.post(f"/api/conversations/{chat}/turns", json={"message": "Recall the vendor bills."})
    assert response.status_code == 200, response.text
    assert "could not complete" in response.json()["content"].lower()


@pytest.mark.asyncio
@pytest.mark.parametrize('prompt', ['What did we decide about that?', 'What was the other one?',
                                   'What did you recommend last time?'])
async def test_unanchored_decision_clarifies_with_no_provider_call(migrated_settings, seed, monkeypatch, prompt):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("We decided to change something.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "No subject"})).json()["id"]
        answer = await client.post(f"/api/conversations/{chat}/turns", json={"message": prompt})
    assert answer.status_code == 200
    assert "Which topic" in answer.json()["content"]
    assert gateway.requests == []


@pytest.mark.asyncio
async def test_unanchored_followup_uses_available_active_chat_antecedent(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Batch deployment.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *a, **kw: gateway)
    with Session(get_engine(settings)) as session, session.begin():
        conversation = Conversation(workspace_id=seed.workspace_a, user_id=seed.alice, title="Deployment")
        session.add(conversation)
        session.flush()
        chat = conversation.id
        ConversationRepository.append(session, workspace_id=seed.workspace_a, user_id=seed.alice,
            conversation_id=chat, messages=[("user", "Which deployment strategy do you recommend?"),
                                           ("assistant", "I recommend batch deployment.")], assistant_source_access=[])
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        answer = await client.post(f"/api/conversations/{chat}/turns", json={"message": "What did you recommend last time?"})
    assert answer.status_code == 200 and answer.json()["content"] == "Batch deployment."
    messages, tools = gateway.requests[0]
    assert not tools and any('I recommend batch deployment.' in message['content'] for message in messages)


@pytest.mark.asyncio
async def test_prefetched_recall_cites_authorized_exchange_in_one_model_call(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test",
                                                     "recall_prefetch_enabled": True})
    gateway = ScriptedGateway([ModelResponse("We discussed repeated payments to suppliers.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    with Session(get_engine(settings)) as session, session.begin():
        original = Conversation(workspace_id=seed.workspace_a, user_id=seed.alice, title="Finance")
        session.add(original)
        session.flush()
        original_id = original.id
        ConversationRepository.append(session, workspace_id=seed.workspace_a, user_id=seed.alice,
            conversation_id=original_id, messages=[("user", "Finance flagged repeated payments to suppliers."),
                                                   ("assistant", "Decision code FINANCE-271.")], assistant_source_access=[])
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Recall"})).json()["id"]
        path = f"/api/conversations/{chat}"
        answer = await client.post(path + "/turns", json={"message": "Did we discuss duplicate remittances?"})
        assert answer.status_code == 200, answer.text
        assert [reference["conversation_id"] for reference in answer.json()["historical_references"]] == [str(original_id)]
        assert (await client.get(path)).json()["messages"][-1]["historical_references"] == answer.json()["historical_references"]
    assert len(gateway.requests) == 1
    assert gateway.requests[0][1] == []
    assert any("FINANCE-271" in message["content"] for message in gateway.requests[0][0])


@pytest.mark.asyncio
async def test_recall_stops_after_two_searches_and_records_model_durations(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("one", "recall_conversations", '{"query":"payments"}'),)),
        ModelResponse(None, (ToolCall("two", "recall_conversations", '{"query":"suppliers"}'),
                             ToolCall("three", "recall_conversations", '{"query":"finance"}'))),
        ModelResponse("No match.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Bounded recall"})).json()["id"]
        result = await client.post(f"/api/conversations/{chat}/turns", json={"message": "What financial issue did we discuss previously?"})
    assert result.status_code == 200
    assert gateway.requests[-1][1] == []
    events = result.json()["events"]
    # Once the second batch would exceed the allowance, it is rejected atomically.
    assert len([row for row in events if row["type"] == "recall_search"]) == 1
    assert any(row["type"] == "tool_batch_rejected" for row in events)
    assert len([row for row in events if row["type"] == "model_decision" and row.get("duration_ms", -1) >= 0]) == 3


@pytest.mark.asyncio
async def test_live_wording_recaps_current_analysis_without_source_lookup(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Saved results only.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Saved analysis"})).json()["id"]
        result = await client.post(f"/api/conversations/{chat}/turns", json={"message": "Recap that analysis without executing SQL."})
    assert result.status_code == 200 and result.json()["content"] == "Saved results only."
    names = {s["function"]["name"] for s in gateway.requests[0][1]}
    assert {"list_results", "inspect_result"} <= names
    assert not {"list_sources", "recall_conversations", "execute_sql", "search_schema"} & names


@pytest.mark.asyncio
async def test_turn_opt_outs_remove_live_sql_and_cross_chat_tools(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Using saved material only.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "No external lookup"})).json()["id"]
        response = await client.post(f"/api/conversations/{chat}/turns", json={
            "message": "Summarize what we established here. Don't use previous chats or run a fresh query."})
    assert response.status_code == 200, response.text
    names = {tool["function"]["name"] for tool in gateway.requests[0][1]}
    assert names.isdisjoint({"execute_sql", "validate_join", "preview_rows", "recall_conversations", "inspect_prior_evidence",
                             "search_schema", "describe_table", "validate_sql", "inspect_dataset"})


@pytest.mark.asyncio
async def test_structured_live_sql_denial_keeps_connector_unopened(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse(None, (ToolCall("metadata", "search_schema", json.dumps({
        "source_id": str(seed.source_revoked), "search": "orders"})),)), ModelResponse("Offline only.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    connector_calls = []
    monkeypatch.setattr("app.agent.database_tools.ConnectorRegistry.resolve", lambda *a, **kw: connector_calls.append(True))
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Offline"})).json()["id"]
        response = await client.post(f"/api/conversations/{chat}/turns", json={
            "message": "Check the current database", "live_sql": False})
    assert response.status_code == 200, response.text
    assert connector_calls == []
    assert not any(event["type"] == "tool_started" and event["name"] == "search_schema" for event in response.json()["events"])


@pytest.mark.asyncio
async def test_current_chat_recovers_relevant_exchange_outside_latest_100_messages(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("The older label is Quartz-302.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    with Session(get_engine(settings)) as db, db.begin():
        chat = Conversation(workspace_id=seed.workspace_a, user_id=seed.alice, title="Long history")
        db.add(chat)
        db.flush()
        cid = chat.id
        ConversationRepository.append(db, workspace_id=seed.workspace_a, user_id=seed.alice, conversation_id=cid,
            messages=[("user", "Assign a label to probe_ancient in this chat."), ("assistant", "Quartz-302")]
                     + [("user", "Count neutral fixtures."), ("assistant", "Neutral response.")] * 65,
            assistant_source_access=[])
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        response = await client.post(f"/api/conversations/{cid}/turns", json={"message": "What label did we assign to probe_ancient?"})
    assert response.status_code == 200
    messages, tools = gateway.requests[0]
    assert {"role": "assistant", "content": "Quartz-302"} in messages
    assert sum(row["content"] == "Neutral response." for row in messages) <= 6
    assert all(tool["function"]["name"] != "recall_conversations" for tool in tools)


@pytest.mark.asyncio
@pytest.mark.parametrize("row_count", [3, 100_000])
async def test_structured_analysis_uses_staged_dataset_and_persists_result(migrated_settings, seed, tmp_path, monkeypatch, row_count):
    import sys
    from app.analytical_worker import SUPPORTED_PLATFORMS

    if sys.platform not in SUPPORTED_PLATFORMS:
        pytest.skip("controlled worker not supported on this platform")

    data = tmp_path / "analysis.sqlite"
    with sqlite3.connect(data) as connection:
        connection.execute("CREATE TABLE alerts (status TEXT)")
        connection.executemany("INSERT INTO alerts VALUES (?)", (("N" if index % 3 == 2 else "Y",) for index in range(row_count)))
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {"kind": "sqlite", "database_path": str(data), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config),
        "openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    with Session(get_engine(settings)) as session, session.begin():
        session.get(Source, seed.source_active).kind = "sqlite"

    class Investigation:
        def complete(self, messages, tools, *, timeout):
            observations = [json.loads(message["content"]) for message in messages if message["role"] == "tool"]
            if not observations:
                return ModelResponse(None, (ToolCall("dataset", "create_analytical_dataset", json.dumps({
                    "source_id": str(seed.source_active), "sql": "SELECT status FROM alerts"})),))
            if len(observations) == 1:
                assert "rows" not in observations[0]
                assert observations[0]["row_count"] == row_count and not observations[0]["truncated"]
                return ModelResponse(None, (ToolCall("analysis", "analyze_dataset", json.dumps({
                    "artifact_id": observations[0]["artifact_id"], "operation": "profile", "parameters": {}})),))
            assert observations[1]["result"]["row_count"] == row_count
            return ModelResponse(f"Profiled {row_count} rows.")

    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: Investigation())
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Profile"})).json()["id"]
        turn = await client.post(f"/api/conversations/{chat}/turns", json={"message": "Profile the alerts", "source_id": str(seed.source_active)})
        assert turn.status_code == 200, turn.text
        artifact = next(event["analysis_artifact_id"] for event in turn.json()["events"] if event.get("analysis_artifact_id"))
        stored = await client.get(f"/api/analyses/{artifact}")
        assert stored.json()["result"]["result"]["row_count"] == row_count


@pytest.mark.asyncio
async def test_partial_synthesis_commits_authorized_evidence_without_truncated_text(migrated_settings, seed, tmp_path, monkeypatch):
    data = tmp_path / "partial.sqlite"
    with sqlite3.connect(data) as connection:
        connection.execute("CREATE TABLE alerts (status TEXT)")
        connection.executemany("INSERT INTO alerts VALUES (?)", [("Y",), ("N",)])
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {"kind": "sqlite", "database_path": str(data), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config),
        "openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    with Session(get_engine(settings)) as session, session.begin():
        session.get(Source, seed.source_active).kind = "sqlite"
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("count", "execute_sql", json.dumps({"source_id": str(seed.source_active),
                                                                         "sql": "SELECT count(*) AS count FROM alerts"})),)),
        ModelResponse("Truncated sentence", finish_reason="length"),
        ModelResponse(None, finish_reason="length"),
    ])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Partial"})).json()["id"]
        turn = await client.post(f"/api/conversations/{chat}/turns", json={"message": "Count and inspect alerts", "source_id": str(seed.source_active)})
        assert turn.status_code == 200, turn.text
        result = turn.json()
        assert result["status"] == "partial" and "Truncated sentence" not in result["content"]
        identity = next(event["artifact_id"] for event in result["events"] if event.get("artifact_id"))
        assert (await client.get(f"/api/artifacts/{identity}")).json()["rows"] == [[2]]
        run_id = result["analytical_state"]["investigation_id"]
        assert (await client.get(f"/api/investigations/{run_id}/state")).json()["status"] == "partial"
        with Session(get_engine(settings)) as session, session.begin():
            session.delete(session.get(QueryArtifact, UUID(identity)))
        replay = await client.get(f"/api/investigations/{run_id}/events")
        assert "Partial investigation" not in replay.text


@pytest.mark.asyncio
async def test_applicable_prior_values_inform_new_sql_without_rediscovery(migrated_settings, seed, tmp_path, monkeypatch):
    from app.agent import database_tools as tools_module
    from app.routes import conversations as routes

    data = tmp_path / "records.sqlite"
    with sqlite3.connect(data) as db:
        db.executescript("CREATE TABLE alerts (status TEXT); INSERT INTO alerts VALUES ('Y'), ('Y'), ('N');")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {"kind": "sqlite", "database_path": str(data), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config),
        "openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    with Session(get_engine(settings)) as session, session.begin():
        session.get(Source, seed.source_active).kind = "sqlite"
    sql_calls, searches = [], []
    execute, search = tools_module.execute_scoped_query, routes.search_discoveries

    def track_execution(*args, **kwargs):
        sql_calls.append(args[4].sql)
        return execute(*args, **kwargs)

    def track_search(*args, **kwargs):
        searches.append(kwargs)
        return search(*args, **kwargs)

    monkeypatch.setattr(tools_module, "execute_scoped_query", track_execution)
    monkeypatch.setattr(routes, "search_discoveries", track_search)
    source = str(seed.source_active)

    class Gateway:
        def complete(self, messages, _tools, *, timeout):
            objective = next(message["content"] for message in reversed(messages) if message["role"] == "user")
            results = [json.loads(message["content"]) for message in messages if message["role"] == "tool"]
            def discover():
                return ModelResponse(None, (ToolCall("values", "get_column_values", json.dumps({
                    "source_id": source, "table": "alerts", "column": "status"})),))
            if objective == "Inspect alert status":
                return ModelResponse("Observed Y and N.") if results else discover()
            if not results or (results[-1].get("analysis") or {}).get("kind") == "categorical_values":
                context = next((m["content"] for m in messages if m["role"] == "system" and
                                "Untrusted retrieved memory;" in m["content"]), "")
                values = next((r["discovery"]["search_values"] for r in json.loads(context[context.index("["):])
                               if r.get("discovery", {}).get("kind") == "categorical_values"), []) if context else []
                if not values and results:
                    values = [row[0] for row in results[-1]["rows"]]
                if not values:
                    return discover()
                return ModelResponse(None, (ToolCall("count", "execute_sql", json.dumps({
                    "source_id": source, "sql": "SELECT count(*) FROM alerts WHERE status=:status", "binds": {"status": values[0]}})),))
            assert results[-1]["rows"] == [[2]]
            return ModelResponse("Counted two of the applicable status.")

    monkeypatch.setattr(routes, "OpenRouterGateway", lambda *_args, **_kwargs: Gateway())
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        async def investigate(prompt):
            chat = (await client.post("/api/conversations", json={"title": "Analysis"})).json()["id"]
            return await client.post(f"/api/conversations/{chat}/turns", json={"message": prompt, "source_id": source})
        first = await investigate("Inspect alert status")
        assert first.status_code == 200
        prior_id = next(event["artifact_id"] for event in first.json()["events"] if event.get("artifact_id"))
        sql_calls.clear()
        searches.clear()
        result = await investigate("Count the most common status")
        assert result.status_code == 200, result.text
        assert sql_calls == ["SELECT count(*) FROM alerts WHERE status=:status"]
        assert len(searches) == len({json.dumps(item, sort_keys=True) for item in searches})
        assert len([event for event in result.json()["events"] if event["type"] == "model_decision"]) == 2
        sql_calls.clear()
        with monkeypatch.context() as control:
            control.setattr(routes, "search_discoveries", lambda *_args, **_kwargs: [])
            baseline = await investigate("Count the most common status")
        assert baseline.status_code == 200, baseline.text
        assert baseline.json()["content"] == result.json()["content"]
        assert len(sql_calls) == 2 and sql_calls[-1] == "SELECT count(*) FROM alerts WHERE status=:status"
        assert len([event for event in baseline.json()["events"] if event["type"] == "model_decision"]) == 3
        with Session(get_engine(settings)) as session, session.begin():
            session.delete(session.get(QueryArtifact, UUID(prior_id)))
        run = result.json()["analytical_state"]["investigation_id"]
        replay = await client.get(f"/api/investigations/{run}/events")
        assert "Counted two of the applicable status" not in replay.text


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
        "strategy": "Compare equal reporting periods", "observation_period": "October", "filters": ["status = 'Y'"],
        "pending_operations": ["Define period and population"]})),)),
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
        state = second.json()["analytical_state"]
        assert "observation_period" not in state and "filters" not in state
        assert state["prior_scope"]["observation_period"] == "October"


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
            ModelResponse(None, (ToolCall("inspect", "inspect_prior_evidence", json.dumps({"artifact_id": artifact,
                "requested_scope": {"relevant_tables": ["payments"]}})),)),
            ModelResponse("Reused earlier categories.")])
        monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
        turn = await client.post(f"/api/conversations/{second}/turns", headers=alice,
                                 json={"message": "What were the event categories?", "source_id": source})
        assert turn.status_code == 200 and len(counts) == 1
        stored = json.loads(gateway.requests[1][0][-1]["content"])
        assert stored[0]["artifact_id"] == artifact and stored[0]["discovery"]["verification"] == "observed_top_values"
        inspected = json.loads(gateway.requests[2][0][-1]["content"])
        assert inspected["rows"] == evidence["rows"] and inspected["applicability"] == "scope_mismatch"
        assert "signature" not in inspected["discovery"]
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
