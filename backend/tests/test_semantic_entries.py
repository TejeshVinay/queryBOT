import sqlite3
import time

import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.agent.database_tools import (
    JoinPathArguments, PatternArguments, QueryArguments, SchemaArguments, ValidateJoinArguments, database_tools,
)
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.main import create_app
from app.persistence.models import Source
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_published_terms_are_retrievable_with_provenance_and_invalidated_by_policy(migrated_settings, seed, tmp_path):
    path = tmp_path / "fixture.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE records (id INTEGER, status TEXT)")
        connection.execute("CREATE TABLE statuses (code TEXT PRIMARY KEY, meaning TEXT)")
        connection.execute("INSERT INTO statuses VALUES ('R', 'Reviewed')")
        connection.executemany("INSERT INTO records VALUES (?, ?)", [(1, "R"), (2, "R"), (3, "U")])
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(path), "fixture_only": True,
    }}}), encoding="utf-8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config)})
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    base = f"/api/sources/{seed.source_active}"
    entry = {"kind": "term", "name": "Review status", "definition": "Current review state",
             "table": "records", "column": "status", "synonyms": ["Disposition"], "provenance": "Synthetic fixture glossary"}
    scope = RequestScope(user_id=seed.bob, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.MEMBER}), auth_kind=AuthKind.FIXTURE)
    tool = database_tools(settings).permitted(scope)["search_business_terms"]
    args = SchemaArguments(source_id=seed.source_active, search="disposition")
    owner = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    tools = database_tools(settings).permitted(owner)
    join = tools["validate_join"].execute(owner, ValidateJoinArguments(source_id=seed.source_active, table="records",
        target_table="statuses", left_columns=["status"], right_columns=["code"]), time.monotonic() + 5)
    unrelated = tools["execute_sql"].execute(owner, QueryArguments(source_id=seed.source_active,
        sql="SELECT count(*) AS matched_keys FROM records"), time.monotonic() + 5)
    patterns = tools["discover_patterns"].execute(owner, PatternArguments(source_id=seed.source_active,
        table="records", columns=["status"]), time.monotonic() + 5)
    relationship = {"kind": "verified_relationship", "name": "Status code lookup",
                    "definition": "Translate review code with the status dictionary",
                    "table": "records", "provenance": "Verified against fixture join"}
    path_tool = database_tools(settings).permitted(scope)["find_join_path"]
    path_args = JoinPathArguments(source_id=seed.source_active, table="records", target_table="statuses")
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        assert (await client.post(base + "/semantics", json=entry, headers=bob)).status_code == 403
        created = await client.post(base + "/semantics", json=entry, headers=alice)
        assert created.status_code == 201 and created.json()["status"] == "draft"
        assert tool.execute(scope, args, time.monotonic() + 5) == []
        publish = base + "/semantics/" + created.json()["id"] + "/publish"
        assert (await client.post(publish, headers=bob)).status_code == 403
        assert (await client.post(publish, headers=alice)).json()["status"] == "published"
        knowledge = tool.execute(scope, args, time.monotonic() + 5)
        assert knowledge[0]["target"]["column"] == "status"
        assert knowledge[0]["provenance"] == "Synthetic fixture glossary"
        schema = database_tools(settings).permitted(scope)["search_schema"].execute(scope, args, time.monotonic() + 5)
        assert schema[0]["name"] == "records" and any(col["name"] == "status" for col in schema[0]["columns"])
        forged = await client.post(base + "/semantics", headers=alice,
                                  json={**relationship, "evidence_id": unrelated["artifact_id"]})
        assert forged.status_code == 422 and "join validation" in forged.json()["error"]["message"]
        verified = await client.post(base + "/semantics", headers=alice,
                                     json={**relationship, "evidence_id": join["artifact_id"]})
        assert verified.status_code == 201
        assert verified.json()["target"]["relationship"]["observed_cardinality"] == "many_to_one"
        assert path_tool.execute(scope, path_args, time.monotonic() + 5)["found"] is False
        publish_relationship = base + "/semantics/" + verified.json()["id"] + "/publish"
        assert (await client.post(publish_relationship, headers=alice)).json()["status"] == "published"
        assert path_tool.execute(scope, path_args, time.monotonic() + 5)["path"][0]["kind"] == "verified"
        discovery = await client.post(base + "/semantics", headers=alice, json={
            "kind": "exploratory_pattern", "name": "Shared review state", "definition": "Two fixture rows share state R",
            "table": "records", "provenance": "Exact composite frequency", "evidence_id": patterns["artifact_id"]})
        assert discovery.status_code == 201 and discovery.json()["target"]["pattern"]["support"] == 2
        discovery_id = discovery.json()["id"]
        rule = {"rule_key": "FROM-DISCOVERY", "description": "Same review state", "table": "records", "record_id": "id",
                "keys": ["status"], "null_keys": "exclude", "minimum_size": 2, "eligibility": [], "discovery_id": discovery_id}
        assert (await client.post(base + "/grouping-rules", headers=alice, json=rule)).status_code == 404
        assert (await client.post(base + f"/semantics/{discovery_id}/publish", headers=alice)).status_code == 200
        lineage = await client.post(base + "/grouping-rules", headers=alice, json=rule)
        assert lineage.status_code == 201 and lineage.json()["specification"]["discovery_id"] == discovery_id
        joined = await client.post(base + "/grouping-rules", headers=alice, json={**rule, "rule_key": "LOOKUP",
            "keys": [], "lookup": {"relationship_id": verified.json()["id"], "keys": ["meaning"]}})
        assert joined.status_code == 201
        join_rule = f"/api/grouping-rules/{joined.json()['id']}"
        validation = (await client.post(join_rule + "/validate", headers=alice)).json()["validation"]
        assert (validation["eligible"], validation["grouped"], validation["unmatched"]) == (3, 2, 1)
        policy = await client.put(base + "/grouping-review-policy", headers=alice, json={
            "expected_version": 0, "reviewers": [str(seed.alice)], "approvers": [str(seed.bob)],
        })
        assert policy.status_code == 200, policy.text
        submitted = await client.post(join_rule + "/submit", headers=alice,
                                      json={"reason": "Review the status lookup against the fixture"})
        assert submitted.status_code == 200, submitted.text
        approved = await client.post(join_rule + "/decision", headers=bob,
                                     json={"approved": True, "reason": "Expected translation"})
        assert approved.status_code == 200, approved.text
        joined_result = (await client.post(join_rule + "/runs", headers=alice)).json()
        assert joined_result["groups"][0]["key"] == [["text", "Reviewed"]]
        assert [member["value"] for member in joined_result["groups"][0]["members"]] == [1, 2]
        assert joined_result["unmatched_records"][0]["value"] == 3
        changed = await client.put(base + "/column-policy", headers=alice,
                                   json={"grant_epoch": 1, "tables": {"records": ["id"], "statuses": ["code"]}})
        assert changed.status_code == 200
        assert tool.execute(scope, args, time.monotonic() + 5) == []
        assert path_tool.execute(scope, path_args, time.monotonic() + 5)["found"] is False
