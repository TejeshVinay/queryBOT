"""Opt-in native tool calling scenario using only the synthetic alert workbook."""
import json
import os
import time
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from app.agent.database_tools import database_tools
from app.agent.gateway import OpenRouterGateway
from app.agent.runtime import AgentRuntime
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.persistence.models import QueryArtifact
from app.settings import Settings
from scripts.register_alerts_fixture import FIXTURES, register


@pytest.mark.skipif(os.environ.get("QB_RUN_LIVE_ALERTS") != "1", reason="live synthetic alert scenario is opt-in")
def test_live_exploratory_alert_totals_and_followup(migrated_settings, seed, tmp_path):
    live = Settings()
    if not live.openrouter_api_key or not live.openrouter_model:
        pytest.skip("OpenRouter credentials or model unavailable")
    settings = migrated_settings.model_copy(update={"data_root": str(tmp_path / "data"),
        "source_config_path": str(tmp_path / "sources.yaml")})
    source_id = register(settings, seed.workspace_a, seed.alice, "xlsx")
    expected = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    gateway = OpenRouterGateway(live.openrouter_api_key.get_secret_value(), live.openrouter_model,
                                stream=live.openrouter_streaming)
    runtime = AgentRuntime(gateway, database_tools(settings), max_decisions=settings.deep_model_decisions,
        max_tool_calls=settings.deep_tool_calls, max_source_executions=settings.deep_source_executions,
        max_sql_repairs=settings.deep_sql_repair_limit)
    result = runtime.run(scope, [
        {"role": "system", "content": "Use tools to discover the schema and verify all data claims. Execute SQL. "
         "Use the same authorized source across follow-ups and explain any filter and join separately."},
        {"role": "user", "content": f"Use datasource {source_id}. Count November 2026 alerts by application display name "
         "using the alert and application tables. Use the Asia/Kolkata calendar month with an exclusive end, "
         "preserve unknown application codes as 'Unknown', and return each label and count in a single SQL result."},
    ], deadline=time.monotonic() + 100)
    assert result.status == "complete", (result.status, result.events)
    assert all(name in (result.content or "") for name in expected["november_by_app"])
    artifacts = [UUID(event["artifact_id"]) for event in result.events if event.get("artifact_id")]
    with Session(get_engine(settings)) as session:
        verified = [json.loads(session.get(QueryArtifact, item).result_json)["rows"] for item in artifacts]
        assert any(len(rows) == 3 and all(len(row) == 2 and isinstance(row[0], str) for row in rows)
                   and dict(rows) == expected["november_by_app"] for rows in verified)
    followup = runtime.run(scope, [*result.messages, {"role": "user",
        "content": "Using the same November scope and application lookup, how many CRITICAL alerts were there "
                   "in each of those same three named buckets? Run a new query and return each label and count."}],
        deadline=time.monotonic() + 100)
    assert followup.status == "complete", (followup.status, followup.events)
    artifacts = [UUID(event["artifact_id"]) for event in followup.events if event.get("artifact_id")]
    with Session(get_engine(settings)) as session:
        verified = [json.loads(session.get(QueryArtifact, item).result_json)["rows"] for item in artifacts]
        assert any(len(rows) == 3 and all(len(row) == 2 and isinstance(row[0], str) for row in rows)
                   and dict(rows) == expected["november_critical_by_app"] for rows in verified)
