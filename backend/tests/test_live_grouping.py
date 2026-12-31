"""Opt-in model-assisted rule formulation using a synthetic workbook and SQLite."""
import os
import sqlite3

import pytest
from httpx import ASGITransport, AsyncClient

from app.main import create_app
from app.rule_workbooks import example_workbook
from app.settings import Settings
from scripts.register_chinook import register_fixture
from tests.support import fixture_token
from tests.test_workbook_grouping_acceptance import workbook


@pytest.mark.skipif(os.environ.get("QB_RUN_LIVE_GROUPING") != "1", reason="live grouping formulation is opt-in")
@pytest.mark.asyncio
@pytest.mark.parametrize("fuzzy", [False, True], ids=["exact", "numeric-fuzzy"])
async def test_live_model_interprets_fixture_workbook_and_proposes_governed_rule(migrated_settings, seed, tmp_path, fuzzy):
    live = Settings()
    if not live.openrouter_api_key or not live.openrouter_model:
        pytest.skip("OpenRouter credentials or model unavailable")
    settings = migrated_settings.model_copy(update={"source_config_path": str(tmp_path / "sources.yaml"),
        "openrouter_api_key": live.openrouter_api_key, "openrouter_model": live.openrouter_model,
        "openrouter_streaming": live.openrouter_streaming, "turn_timeout_seconds": 120})
    database = tmp_path / "grouping.sqlite"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE alerts (id INTEGER PRIMARY KEY, account TEXT, channel TEXT, amount INTEGER)")
        connection.executemany("INSERT INTO alerts VALUES (?, ?, ?, ?)", [
            (1, "A", "card", 50), (2, "A", "card", 100), (3, "A", "card", 150), (4, "A", "cash", 200), (5, None, "card", 250),
        ])
    source_id = register_fixture(settings, seed.workspace_a, seed.alice, database, kind="sqlite",
                                 alias="GROUPING_TEST", display_name="Grouping test fixture")
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        content = workbook({"Grouping ID": "FUZZY-01", "Relevant Data Fields": "account, channel, amount",
            "Natural Language Grouping Rule": "Group at least two alerts with the same account and channel. Exclude missing keys. Use the given numeric membership function and cutoff.",
            "Quantitative Attribute": "amount", "Membership Points": "[[50,0],[150,1]]", "Membership Threshold": 0.5,
            "Expected Alert Groups": "[[2,3]]"}) if fuzzy else example_workbook()
        imported = await client.post("/api/rule-imports", content=content, headers={**alice,
            "Content-Type": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"})
        assert imported.status_code == 201
        import_id = imported.json()["id"]
        conversation = (await client.post("/api/conversations", headers=alice, json={"title": "Fixture grouping"})).json()
        prompt = (f"Use inspect_rule_import for position 1 in workbook import {import_id}. Use describe_table "
                  f"for the alerts table in datasource {source_id} to verify its primary key and the workbook fields. "
                  "Do not add unrelated eligibility filters. Rows with missing keys stay ungrouped. Then call propose_grouping_rule "
                  f"with the workbook's rule ID, grouping keys and minimum size. Link import_id {import_id} and "
                  "import_position 1 in the draft. Leave execution for review and approval.")
        if fuzzy:
            prompt += " Use the workbook membership points and threshold in the membership field, not a guessed hard cutoff. Give a rationale."
        turn = await client.post(f"/api/conversations/{conversation['id']}/turns", headers=alice,
                                 json={"message": prompt, "source_id": str(source_id)})
        assert turn.status_code == 200, turn.json()
        events = turn.json()["events"]
        assert any(event["name"] == "inspect_rule_import" for event in events if event["type"] == "tool_result")
        assert any(event["name"] == "describe_table" for event in events if event["type"] == "tool_result"), events
        proposals = [event["rule_proposal"] for event in events if "rule_proposal" in event]
        assert proposals, (turn.json()["content"], events)
        proposal = proposals[-1]
        assert proposal["source_id"] == str(source_id)
        assert set(proposal["draft"]["keys"]) == {"account", "channel"} and proposal["draft"]["minimum_size"] == 2
        assert proposal["draft"]["null_keys"] == "exclude" and proposal["draft"]["import_id"] == import_id
        if fuzzy:
            assert proposal["draft"]["membership"] == {"column": "amount", "points": [[50, 0], [150, 1]], "threshold": 0.5}
        base = f"/api/sources/{source_id}/grouping-rules"
        assert (await client.get(base, headers=alice)).json() == []
        reviewed = {**proposal["draft"], "workbook_confirmed": True,
                    "rationale": "The fixture specifies account and channel for joint triage.",
                    "outcome_explanation": "The sample has one repeated account/channel pair and two unmatched records."}
        created = await client.post(base, headers=alice, json=reviewed)
        assert created.status_code == 201
        rule = f"/api/grouping-rules/{created.json()['id']}"
        validation = (await client.post(rule + "/validate", headers=alice)).json()["validation"]
        assert (validation["eligible"], validation["grouped"], validation["unmatched"]) == ((5, 2, 3) if fuzzy else (5, 3, 2))
        if fuzzy:
            assert validation["expected_outcome"]["status"] == "match"
        bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
        policy = {"expected_version": 0, "reviewers": [str(seed.alice)], "approvers": [str(seed.bob)]}
        assert (await client.put(f"/api/sources/{source_id}/grouping-review-policy", headers=alice, json=policy)).status_code == 200
        assert (await client.post(rule + "/submit", headers=alice, json={"reason": "Review fixture"})).status_code == 200
        assert (await client.post(rule + "/decision", headers=bob,
            json={"approved": True, "reason": "Synthetic fixture matches the expected records."})).status_code == 200
        executed = (await client.post(rule + "/runs", headers=alice)).json()
        assert [member["value"] for member in executed["groups"][0]["members"]] == ([2, 3] if fuzzy else [1, 2, 3])
        if fuzzy:
            assert [member["membership"] for member in executed["groups"][0]["members"]] == [0.5, 1.0]
