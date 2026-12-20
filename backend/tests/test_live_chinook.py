"""Opt-in live OpenRouter/Chinook checkpoint; sends only public fixture metadata/data."""
import os
import sqlite3
import time
import json
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.agent.database_tools import database_tools
from app.agent.gateway import OpenRouterGateway
from app.agent.runtime import AgentRuntime, ToolRegistry
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.models import QueryArtifact
from app.settings import Settings
from scripts.register_chinook import register
from app.main import create_app
from httpx import ASGITransport, AsyncClient
from tests.support import fixture_token


@pytest.mark.skipif(os.environ.get("QB_RUN_LIVE_CHINOOK") != "1", reason="live OpenRouter checkpoint is opt-in")
def test_live_model_queries_chinook(migrated_settings, seed, tmp_path):
    live = Settings()
    if not live.openrouter_api_key or not live.openrouter_model:
        pytest.skip("OpenRouter credentials or model unavailable")
    settings = migrated_settings.model_copy(update={"source_config_path": str(tmp_path / "sources.yaml")})
    source_id = register(settings, seed.workspace_a, seed.alice)
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    gateway = OpenRouterGateway(live.openrouter_api_key.get_secret_value(), live.openrouter_model,
                                stream=live.openrouter_streaming)
    runtime = AgentRuntime(gateway, database_tools(settings))
    result = runtime.run(scope, [{"role": "system", "content": "Use tools to verify your answer. Never invent results."},
        {"role": "user", "content": f"In source {source_id}, how many artists are there? Discover the relevant schema and run SQL to count them."}],
        deadline=time.monotonic() + 90)
    assert result.status == "complete", (result.status, result.events)
    artifacts = [event["artifact_id"] for event in result.events if event.get("artifact_id")]
    assert artifacts, "model did not execute a query"
    with Session(get_engine(settings)) as session:
        artifact = session.get(QueryArtifact, UUID(artifacts[-1]))
        assert artifact is not None and "275" in artifact.result_json
    assert "275" in (result.content or "")
    followup = runtime.run(scope, [*result.messages, {"role": "user", "content":
        "How many albums are there in the same source? Verify with a query."}], deadline=time.monotonic() + 90)
    assert followup.status == "complete", (followup.status, followup.events)
    followup_ids = [event["artifact_id"] for event in followup.events if event.get("artifact_id")]
    assert followup_ids, "model did not execute a follow-up query"
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "chinook" / "Chinook.sqlite"
    with sqlite3.connect(fixture) as db:
        expected = db.execute("SELECT COUNT(*) FROM Album").fetchone()[0]
    with Session(get_engine(settings)) as session:
        artifact = session.get(QueryArtifact, UUID(followup_ids[-1]))
        assert artifact is not None and str(expected) in artifact.result_json
    assert str(expected) in (followup.content or "")


@pytest.mark.asyncio
@pytest.mark.skipif(os.environ.get("QB_RUN_LIVE_CHINOOK") != "1", reason="live OpenRouter checkpoint is opt-in")
async def test_live_agent_compares_revenue_and_investigates_volume(migrated_settings, seed, tmp_path):
    live = Settings()
    if not live.openrouter_api_key or not live.openrouter_model:
        pytest.skip("OpenRouter credentials or model unavailable")
    settings = migrated_settings.model_copy(update={"source_config_path": str(tmp_path / "sources.yaml"),
        "openrouter_api_key": live.openrouter_api_key, "openrouter_model": live.openrouter_model,
        "openrouter_streaming": live.openrouter_streaming})
    source = register(settings, seed.workspace_a, seed.alice)
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "chinook" / "Chinook.sqlite"
    with sqlite3.connect(fixture) as db:
        expected = db.execute("""SELECT g.Name, round(sum(il.UnitPrice * il.Quantity),2), sum(il.Quantity)
            FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId
            GROUP BY g.GenreId ORDER BY sum(il.UnitPrice * il.Quantity) DESC LIMIT 2""").fetchall()
    headers = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    start = time.monotonic()
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        conversation = (await client.post("/api/conversations", headers=headers, json={"title": "Revenue analysis"})).json()["id"]
        result = await client.post(f"/api/conversations/{conversation}/turns", headers=headers,
            json={"message": "Which two music genres have the greatest sales revenue? Investigate whether the difference is driven by volume or price. Give their names, revenue, and number of units sold; validate the joins and explain your findings.",
                  "source_id": str(source), "effort": "deep"})
        assert result.status_code == 200, result.text
        response = result.json()
        events = response["events"]
        artifacts = {UUID(event["artifact_id"]) for event in events if event.get("artifact_id")}
        assert len(artifacts) >= 2, events
        assert any(event["name"] == "validate_join" for event in events if event["type"] == "tool_result") or len(artifacts) >= 3
        with Session(get_engine(settings)) as session:
            rows = [row for artifact in artifacts for row in json.loads(session.get(QueryArtifact, artifact).result_json)["rows"]]
        for name, revenue, units in expected:
            assert name in response["content"]
            assert any(name in row and any(isinstance(cell, (int, float)) and abs(cell - revenue) < 0.01 for cell in row)
                       and units in row for row in rows), (expected, rows)
        decisions = [event for event in events if event["type"] == "model_decision"]
        print(json.dumps({"expected": expected, "model_decisions": len(decisions), "sql_artifacts": len(artifacts),
             "duplicate_actions": sum(event["type"] == "tool_reused" for event in events),
             "tokens": sum((event.get("usage") or {}).get("total_tokens", 0) for event in decisions),
             "latency_seconds": round(time.monotonic() - start, 2)}))


@pytest.mark.skipif(os.environ.get("QB_RUN_LIVE_BASELINE") != "1", reason="live baseline comparison is opt-in")
def test_live_baseline_budget_comparison(migrated_settings, seed, tmp_path):
    """Measure the previous prompt and limits on the same fixture question."""
    live = Settings()
    if not live.openrouter_api_key or not live.openrouter_model:
        pytest.skip("OpenRouter credentials or model unavailable")
    settings = migrated_settings.model_copy(update={"source_config_path": str(tmp_path / "sources.yaml")})
    source = register(settings, seed.workspace_a, seed.alice)
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    registry = ToolRegistry()
    for name, tool in database_tools(settings).permitted(scope).items():
        if name not in {"search_discoveries", "inspect_prior_evidence", "profile_table", "validate_sql", "explain_sql"}:
            registry.register(tool)
    start = time.monotonic()
    result = AgentRuntime(OpenRouterGateway(live.openrouter_api_key.get_secret_value(), live.openrouter_model,
        stream=live.openrouter_streaming), registry).run(scope, [{"role": "system", "content":
        "You are QueryBOT, investigating authorized database sources. Each turn allows at most 4 database executions and 8 tool calls. Start with search_schema and move directly to execute_sql once the target tables and columns are clear; avoid exploratory previews, profiles or join validation unless needed to resolve ambiguity. Report SQL and truncation. Use only verified tool evidence."},
        {"role": "user", "content": f"Use source {source}. Which two music genres have the greatest sales revenue? Investigate whether the difference is driven by volume or price. Give their names, revenue, and number of units sold; validate the joins and explain your findings."}],
        deadline=time.monotonic() + 60)
    artifacts = {UUID(event["artifact_id"]) for event in result.events if event.get("artifact_id")}
    fixture = Path(__file__).resolve().parents[2] / "fixtures" / "chinook" / "Chinook.sqlite"
    with sqlite3.connect(fixture) as db:
        expected = db.execute("""SELECT g.Name, round(sum(il.UnitPrice * il.Quantity),2), sum(il.Quantity)
            FROM InvoiceLine il JOIN Track t ON t.TrackId=il.TrackId JOIN Genre g ON g.GenreId=t.GenreId
            GROUP BY g.GenreId ORDER BY sum(il.UnitPrice * il.Quantity) DESC LIMIT 2""").fetchall()
    with Session(get_engine(settings)) as session:
        rows = [row for artifact in artifacts for row in json.loads(session.get(QueryArtifact, artifact).result_json)["rows"]]
    grounded = sum(any(name in row and any(isinstance(cell, (int, float)) and abs(cell - revenue) < 0.01 for cell in row)
                       and units in row for row in rows) for name, revenue, units in expected)
    decisions = [event for event in result.events if event["type"] == "model_decision"]
    print(json.dumps({"baseline_status": result.status, "reference_rows_grounded": grounded,
        "model_decisions": len(decisions), "sql_artifacts": len(artifacts),
        "duplicate_actions": sum(event["type"] == "tool_reused" for event in result.events),
        "tokens": sum((event.get("usage") or {}).get("total_tokens", 0) for event in decisions),
        "latency_seconds": round(time.monotonic() - start, 2)}))
    assert grounded <= len(expected)
