import asyncio
from threading import Event

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from app.agent.gateway import ModelResponse, ScriptedGateway, ToolCall
from app.main import create_app
from app.db import get_engine
from app.persistence.models import MemoryFact
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_testing_recommendation_resolves_only_one_saved_project(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("pytest."), ModelResponse("Which project?")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        async def ask(prompt):
            chat = (await client.post("/api/conversations", json={"title": "New chat"})).json()["id"]
            assert (await client.post(f"/api/conversations/{chat}/turns", json={"message": prompt})).status_code == 200
        await ask("Remember that my project Atlas uses FastAPI and PostgreSQL.")
        await ask("Suggest a testing framework suitable for my project.")
        await ask("Remember that Orion uses TypeScript and MongoDB.")
        await ask("Suggest a testing framework suitable for my project.")
    assert "FastAPI" in str(gateway.requests[0][0])
    assert "FastAPI" not in str(gateway.requests[1][0]) and "MongoDB" not in str(gateway.requests[1][0])


@pytest.mark.asyncio
async def test_live_wording_persists_project_revisions_and_forgets_saved_editor(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("MySQL."), ModelResponse("TypeScript.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Memory commands"})).json()["id"]
        async def turn(message, cid=chat):
            return await client.post(f"/api/conversations/{cid}/turns", json={"message": message})
        saved = await turn("Remember that my project Atlas uses FastAPI and PostgreSQL.")
        assert saved.status_code == 200 and "Saved" in saved.json()["content"]
        assert (await turn("Remember that Orion uses TypeScript and MongoDB.")).status_code == 200
        assert (await turn("Remember that Atlas uses PostgreSQL.")).status_code == 200
        assert (await turn("We have migrated Atlas from PostgreSQL to MySQL. Update your memory.")).status_code == 200
        assert (await turn("Remember that my preferred editor is Neovim.")).status_code == 200
        active = {r["key"]: r["value"] for r in (await client.get("/api/memory/personal")).json()}
        assert active == {"project atlas database": "MySQL", "project atlas framework": "FastAPI",
                          "project orion database": "MongoDB", "project orion language": "TypeScript", "editor preference": "Neovim"}
        with Session(get_engine(settings)) as db:
            old = db.scalar(select(MemoryFact).where(MemoryFact.key == "project atlas database", MemoryFact.active.is_(False)))
            assert old and old.value == "PostgreSQL"
        forgotten = await turn("Forget my editor preference.")
        assert forgotten.status_code == 200 and "Forgot" in forgotten.json()["content"]
        assert all(r["key"] != "editor preference" for r in (await client.get("/api/memory/personal")).json())
        other = (await client.post("/api/conversations", json={"title": "Independent chat"})).json()["id"]
        assert (await turn("What database does Atlas currently use?", other)).status_code == 200
        assert (await turn("Which language does Orion use?", other)).status_code == 200
        assert "MySQL" in str(gateway.requests[0][0]) and "MongoDB" not in str(gateway.requests[0][0])
        assert "TypeScript" in str(gateway.requests[1][0]) and all(not tools for _, tools in gateway.requests)


@pytest.mark.asyncio
async def test_explicit_correction_supersedes_fact_without_rewriting_transcript(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Noted."), ModelResponse("Updated."), ModelResponse("PostgreSQL.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Database decision"})).json()["id"]
        path = f"/api/conversations/{chat}"
        for action, value in (("remember", "MongoDB"), ("update", "PostgreSQL")):
            response = await client.post(path + "/turns", json={"message": f"Use {value} for the database.", "memory": {
                "scope": "conversation", "operation": action, "key": "database", "value": value}})
            assert response.status_code == 200, response.text
        ledger = (await client.get(path + "/memory")).json()
        assert [(entry["key"], entry["value"]) for entry in ledger] == [("database", "PostgreSQL")]
        assert ledger[0]["supersedes_id"] and ledger[0]["source_message_id"]
        assert (await client.post(path + "/turns", json={"message": "Which database are we using?"})).status_code == 200
        assert any("active" in row["content"].lower() and "database" in row["content"] and "PostgreSQL" in row["content"]
                   for row in gateway.requests[-1][0] if row["role"] == "system")
        transcript = (await client.get(path)).json()["messages"]
        assert transcript[0]["content"] == "Use MongoDB for the database."


@pytest.mark.asyncio
async def test_personal_memory_controls_isolation_and_forget(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Answer.")] * 5)
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Private memory"})).json()["id"]
        path = f"/api/conversations/{chat}"
        memory = {"operation": "remember", "key": "editor", "value": "special-editor-307"}
        assert (await client.post("/api/memory/personal", json=memory)).status_code == 200
        assert (await client.get("/api/memory/personal", headers={"Authorization": f"Bearer {fixture_token('bob')}"})).json() == []
        assert (await client.patch(path + "/memory/settings", json={"personal_memory": False, "previous_chats": False})).status_code == 200
        assert (await client.post(path + "/turns", json={"message": "Recall my previous chats about the editor."})).status_code == 200
        assert 'special-editor-307' not in str(gateway.requests[-1][0])
        assert 'recall_conversations' not in str(gateway.requests[-1][1])
        assert (await client.patch(path + "/memory/settings", json={"personal_memory": True})).status_code == 200
        assert (await client.post(path + "/turns", json={"message": "Which editor do I prefer?"})).status_code == 200
        assert 'special-editor-307' in str(gateway.requests[-1][0])
        assert (await client.post("/api/memory/personal", json={"operation": "forget", "key": "editor"})).status_code == 200
        assert (await client.get("/api/memory/personal")).json() == []
        assert (await client.post(path + "/turns", json={"message": "Which editor do I prefer?"})).status_code == 200
        assert 'special-editor-307' not in str(gateway.requests[-1][0])


@pytest.mark.asyncio
async def test_forget_keeps_original_command_but_excludes_it_from_model_context(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Acknowledged: unique-private-editor."), ModelResponse("No preference saved.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Memory command"})).json()["id"]
        path = f"/api/conversations/{chat}"
        assert (await client.post(path + "/turns", json={"message": "Remember editor: unique-private-editor"})).status_code == 200
        assert (await client.post("/api/memory/personal", json={"operation": "forget", "key": "editor"})).status_code == 200
        assert (await client.post(path + "/turns", json={"message": "Which editor do I prefer?"})).status_code == 200
        assert "unique-private-editor" not in str(gateway.requests[-1][0])
        assert "unique-private-editor" in (await client.get(path)).json()["messages"][0]["content"]


@pytest.mark.asyncio
async def test_temporary_turn_does_not_save_chat_or_read_memory(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Temporary answer.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        await client.post("/api/memory/personal", json={"operation": "remember", "key": "editor", "value": "special-editor-932"})
        result = await client.post("/api/conversations/temporary/turns", json={"message": "Recall my previous chats about my editor."})
        assert result.status_code == 200, result.text
        assert result.json()["content"] == "Temporary answer."
        assert (await client.get("/api/conversations")).json() == []
        assert 'special-editor-932' not in str(gateway.requests[0][0])
    assert gateway.requests[0][1] == []


@pytest.mark.asyncio
async def test_delete_conversation_removes_derived_personal_memory(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Noted.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Remember a language"})).json()["id"]
        path = f"/api/conversations/{chat}"
        assert (await client.post(path + "/turns", json={"message": "Remember that I prefer Python."})).status_code == 200
        assert (await client.get("/api/memory/personal")).json()[0]["value"] == "Python"
        assert (await client.delete(path, headers={"Authorization": f"Bearer {fixture_token('bob')}"})).status_code == 404
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(path)).status_code == 404
        assert (await client.get("/api/memory/personal")).json() == []


@pytest.mark.asyncio
async def test_source_note_deletion_excludes_answers_derived_from_note(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([
        ModelResponse(None, (ToolCall("notes", "search_personal_notes", '{"source_id":"%s"}' % seed.source_active),)),
        ModelResponse("I found private-note-marker."), ModelResponse("No current note."),
    ])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        notes = f"/api/sources/{seed.source_active}/notes"
        note = (await client.post(notes, json={"title": "My note", "body": "private-note-marker"})).json()
        chat = (await client.post("/api/conversations", json={"title": "Source notes"})).json()["id"]
        path = f"/api/conversations/{chat}"
        assert (await client.post(path + "/turns", json={"message": "Use my notes."})).status_code == 200
        assert "private-note-marker" in str(gateway.requests[1][0])
        assert (await client.delete(f"{notes}/{note['id']}")).status_code == 204
        assert (await client.post(path + "/turns", json={"message": "Any note?"})).status_code == 200
        assert "private-note-marker" not in str(gateway.requests[-1][0])


@pytest.mark.asyncio
async def test_slow_turn_cannot_overwrite_newer_explicit_correction(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    started, finish = Event(), Event()

    class SlowGateway(ScriptedGateway):
        def complete(self, messages, tools, *, timeout):
            started.set()
            assert finish.wait(10)
            return super().complete(messages, tools, timeout=timeout)

    gateway = SlowGateway([ModelResponse("Updated.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Concurrent corrections"})).json()["id"]
        assert (await client.post("/api/memory/personal", json={
            "operation": "remember", "key": "editor", "value": "initial"})).status_code == 200
        pending = asyncio.create_task(client.post(f"/api/conversations/{chat}/turns", json={
            "message": "Update editor: older", "memory": {"operation": "update", "key": "editor", "value": "older"}}))
        try:
            assert await asyncio.to_thread(started.wait, 8)
            newer = await client.post("/api/memory/personal", json={"operation": "update", "key": "editor", "value": "newer"})
            assert newer.status_code == 200
        finally:
            finish.set()
        assert (await pending).status_code == 409
        assert (await client.get("/api/memory/personal")).json()[0]["value"] == "newer"


@pytest.mark.asyncio
async def test_do_not_remember_this_chat_disables_later_writes_without_deleting_it(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("Acknowledged."), ModelResponse("Noted.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "No memory writes"})).json()["id"]
        path = f"/api/conversations/{chat}"
        assert (await client.post(path + "/turns", json={"message": "Don't remember this conversation."})).status_code == 200
        denied = await client.post(path + "/turns", json={"message": "Remember editor: private-preference"})
        assert denied.status_code == 409
        assert (await client.get("/api/memory/personal")).json() == []
        assert (await client.get(path)).json()["messages"][0]["content"] == "Don't remember this conversation."


@pytest.mark.asyncio
async def test_superseded_fact_answer_stays_visible_but_is_not_reused_as_context(migrated_settings, seed, monkeypatch):
    settings = migrated_settings.model_copy(update={"openrouter_api_key": SecretStr("test"), "openrouter_model": "test"})
    gateway = ScriptedGateway([ModelResponse("The old editor was OldEditor."), ModelResponse("NewEditor.")])
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *args, **kwargs: gateway)
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test", headers=headers) as client:
        chat = (await client.post("/api/conversations", json={"title": "Historical preferences"})).json()["id"]
        path = f"/api/conversations/{chat}"
        for action, editor in (("remember", "OldEditor"), ("update", "NewEditor")):
            assert (await client.post("/api/memory/personal", json={"operation": action, "key": "editor", "value": editor})).status_code == 200
            assert (await client.post(path + "/turns", json={"message": "Which editor is active?"})).status_code == 200
        assert "OldEditor" in (await client.get(path)).json()["messages"][1]["content"]
        assert "OldEditor" not in str(gateway.requests[-1][0])
        assert "NewEditor" in str(gateway.requests[-1][0])
