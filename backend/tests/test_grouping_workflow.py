import sqlite3
import json
import time
from uuid import UUID, uuid4

import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.agent.database_tools import database_tools
from app.agent.gateway import ModelResponse, ScriptedGateway, ToolCall
from app.agent.runtime import AgentRuntime
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.connectors.registry import ConnectorRegistry
from app.db import get_engine
from app.grouping import (DraftRule, FixedWindow, ReviewPolicy, configure_review, create_rule, decide_rule,
                          group_records, grouping_page, run_rule, submit_rule, validate_rule)
from app.main import create_app
from app.persistence.models import Source
from tests.support import fixture_token
from tests.test_rule_imports import XLSX, workbook


def test_fixed_windows_are_half_open_and_normalize_timezones():
    rule = DraftRule(rule_key="WINDOW", description="Fixed UTC hours", table="alerts", record_id="id",
                    keys=["account"], eligibility=[], null_keys="exclude", minimum_size=2,
                    window=FixedWindow(column="observed_at", seconds=3600, anchor="2026-01-01T00:00:00Z"))
    rows = [
        ("integer", 1, "text", "A", "text", "2026-01-01T00:00:00Z"),
        ("integer", 2, "text", "A", "text", "2026-01-01T06:29:59+05:30"),
        ("integer", 3, "text", "A", "text", "2026-01-01T01:00:00Z"),
        ("integer", 4, "text", "A", "text", "2026-01-01T01:59:59Z"),
        ("integer", 5, "text", "A", "null", None),
    ]
    outcome = group_records(uuid4(), rule, rows)
    assert [[member["value"] for member in group["members"]] for group in outcome["groups"]] == [[1, 2], [3, 4]]
    assert outcome["grouped"] == 4 and outcome["eligible"] == 5


def test_grouping_batches_one_snapshot_beyond_normal_query_cap(migrated_settings, seed, tmp_path):
    path = tmp_path / "large.sqlite"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE records (id INTEGER PRIMARY KEY, account TEXT)")
        connection.executemany("INSERT INTO records VALUES (?, ?)", (
            (index, "A" if index <= 10000 else "B" if index <= 12000 else None)
            for index in range(1, 12006)))
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {"kind": "sqlite",
        "database_path": str(path), "fixture_only": True}}}), encoding="utf-8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config), "result_max_rows": 100,
                                                     "import_max_rows": 20_000})
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a, roles=frozenset({Role.OWNER}),
                         auth_kind=AuthKind.FIXTURE)
    draft = DraftRule(rule_key="LARGE", description="Group records by account", table="records",
                     record_id="id", keys=["account"], eligibility=[], null_keys="exclude", minimum_size=2)
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
        registry = ConnectorRegistry(settings)
        rule_id = UUID(create_rule(session, scope, seed.source_active, draft)["id"])
        measured = validate_rule(session, registry, scope, rule_id, time.monotonic() + 15)["validation"]
        assert measured["eligible_count_sql"] == measured["eligible"] == 12005 and measured["grouped"] == 12000
        configure_review(session, scope, seed.source_active, ReviewPolicy(
            expected_version=0, reviewers=[seed.alice], approvers=[seed.bob]))
        submit_rule(session, scope, rule_id, "Review large population")
        reviewer = RequestScope(user_id=seed.bob, workspace_id=seed.workspace_a,
                                roles=frozenset({Role.MEMBER}), auth_kind=AuthKind.FIXTURE)
        decide_rule(session, reviewer, rule_id, True, "Independent population matches")
        result = run_rule(session, registry, scope, rule_id, time.monotonic() + 15)
        page = grouping_page(result)
        assert page["unmatched"] == 5
        assert [group["member_count"] for group in page["groups"]] == [10000, 2000]
        assert len(page["groups"][0]["members"]) == 100 and page["groups"][0]["next_member_offset"] == 100


@pytest.mark.asyncio
async def test_import_validate_approve_execute_and_review_exact_rule(migrated_settings, seed, tmp_path):
    source_file = tmp_path / "alerts.sqlite"
    with sqlite3.connect(source_file) as db:
        db.execute("CREATE TABLE alerts (id INTEGER, account TEXT, channel TEXT, state TEXT)")
        db.executemany("INSERT INTO alerts VALUES (?, ?, ?, ?)", [
            (1, "A", "card", "R"), (2, "A", "card", "R"), (3, "A", "card", "R"),
            (4, "B", "card", "R"), (5, "B", "card", "R"), (6, "C", "card", "R"),
            (7, None, "card", "R"), (8, "A", "card", "C"),
        ])
        db.execute("ALTER TABLE alerts ADD COLUMN notes TEXT")
        db.executemany("UPDATE alerts SET notes = ? WHERE id = ?", [
            ("Red blue", 1), ("red blue green", 2), ("Blue green", 3), ("unrelated", 4), ("", 5),
        ])
        db.execute("ALTER TABLE alerts ADD COLUMN embeddings TEXT")
        db.executemany("UPDATE alerts SET embeddings = ? WHERE id = ?", [
            ("[1,0]", 1), ("[0.8,0.6]", 2), ("[0,1]", 3), ("[0,1]", 4), ("[0,2]", 5),
        ])
    source_config = tmp_path / "sources.yaml"
    source_config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(source_file), "fixture_only": True,
    }}}), encoding="utf-8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(source_config), "result_max_rows": 2})
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        imported = await client.post("/api/rule-imports", content=workbook(), headers={**alice, "Content-Type": XLSX})
        assert imported.status_code == 201
        draft = {"rule_key": "DEMO-01", "description": "Same account and channel in state R", "table": "alerts",
                 "workbook_confirmed": True, "rationale": "Check repeat alerts for the same account and channel",
                 "record_id": "id", "keys": ["account", "channel"], "eligibility": [
                     {"column": "state", "equals": "R"},
                     {"column": "id", "comparison": "gte", "equals": 1},
                 ],
                 "null_keys": "exclude", "minimum_size": 2, "import_id": imported.json()["id"], "import_position": 1}
        base = f"/api/sources/{seed.source_active}/grouping-rules"
        tool_call = ToolCall("proposal", "propose_grouping_rule",
            json.dumps({"source_id": str(seed.source_active), "draft": draft}))
        agent = AgentRuntime(ScriptedGateway([ModelResponse(None, (tool_call,)), ModelResponse("Review the proposed draft.")]),
                             database_tools(settings))
        scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a, roles=frozenset({Role.OWNER}),
                             auth_kind=AuthKind.FIXTURE)
        proposal = agent.run(scope, [], deadline=time.monotonic() + 5)
        assert proposal.status == "complete"
        metadata = next(event["rule_proposal"] for event in proposal.events if "rule_proposal" in event)
        assert metadata["draft"]["keys"] == draft["keys"]
        assert (await client.get(base, headers=alice)).json() == []
        created = await client.post(base, json=draft, headers=alice)
        assert created.status_code == 201
        rule = "/api/grouping-rules/" + created.json()["id"]
        assert (await client.post(rule + "/runs", headers=alice)).status_code == 409
        validated = await client.post(rule + "/validate", headers=alice)
        assert validated.status_code == 200
        stats = validated.json()["validation"]
        assert (stats["eligible"], stats["grouped"], stats["unmatched"]) == (7, 5, 2)
        assert metadata["exact_preview"]["variants"][0]["membership_sha256"] == stats["membership_sha256"]
        assert stats["coverage"] == pytest.approx(5 / 7)
        approval = {"approved": True, "reason": "Independent fixture counts match"}
        assert (await client.post(rule + "/decision", headers=bob, json=approval)).status_code == 403
        assert (await client.post(rule + "/decision", headers=alice, json=approval)).status_code == 409
        policy_path = f"/api/sources/{seed.source_active}/grouping-review-policy"
        assignments = {"expected_version": 0, "reviewers": [str(seed.alice)], "approvers": [str(seed.bob)]}
        assert (await client.put(policy_path, headers=bob, json=assignments)).status_code == 403
        configured = await client.put(policy_path, headers=alice, json=assignments)
        assert configured.status_code == 200 and configured.json()["policy"]["version"] == 1
        assert (await client.put(policy_path, headers=alice, json=assignments)).status_code == 409

        async def approve(path):
            submitted = await client.post(path + "/submit", headers=alice, json={"reason": "Review fixture"})
            assert submitted.status_code == 200
            return await client.post(path + "/decision", headers=bob, json=approval)

        assert (await approve(rule)).json()["status"] == "approved"
        version_two = await client.post(base, json=draft, headers=alice)
        assert version_two.json()["version"] == 2 and version_two.json()["status"] == "draft"
        first = await client.post(rule + "/runs", headers=alice)
        second = await client.post(rule + "/runs", headers=alice)
        assert first.status_code == second.status_code == 201
        run = first.json()
        assert run["original"] == second.json()["original"]
        assert [len(group["members"]) for group in run["groups"]] == [3, 2]
        assert [(row["value"], row["reason"]) for row in run["unmatched_records"]] == [
            (6, "below_minimum"), (7, "missing_key")]
        target = run["groups"][0]
        path = "/api/grouping-runs/" + run["id"]
        member_page = path + f"/groups/{target['id']}/members"
        assert (await client.get(member_page + "?limit=1", headers=alice)).json() == {
            "members": target["members"][:1], "next_offset": 1,
        }
        removal = {"group_id": target["id"], "member_id": target["members"][0]["id"], "reason": "Fixture correction"}
        assert (await client.post(path + "/removals", headers=bob, json=removal)).status_code == 403
        edited = (await client.post(path + "/removals", headers=alice, json=removal)).json()
        assert edited["grouped"] == 4 and edited["original"]["grouped"] == 5
        assert edited["unmatched_records"][0]["reason"] == "removed_in_review"
        assert edited["original"]["unmatched_records"] == run["unmatched_records"]
        assert (await client.get(member_page + "?original=true&limit=1", headers=alice)).json()["members"] == target["members"][:1]
        assert edited["audit"][0]["reason"] == "Fixture correction"
        assert (await client.post(path + "/submit", headers=alice, json={"reason": "Reviewed"})).status_code == 200
        stale = await client.post(path + "/decision", headers=bob,
                                  json={"action": "approve", "reason": "Reviewed", "expected_review_events": 0})
        assert stale.status_code == 409 and "review changed" in stale.json()["error"]["message"]
        approved = await client.post(path + "/decision", headers=bob,
                                     json={"action": "approve", "reason": "Reviewed", "expected_review_events": 2})
        assert approved.json()["status"] == "approved"
        assert (await client.post(path + "/removals", headers=alice, json=removal)).status_code == 409
        removed_value = target["members"][0]["value"]
        improved = await client.post(base, headers=alice, json={**draft, "description": "Refined review rule",
            "feedback_run_id": run["id"], "eligibility": [*draft["eligibility"],
                {"column": "id", "comparison": "ne", "equals": removed_value}]})
        assert improved.status_code == 201 and improved.json()["version"] == 3
        assert improved.json()["specification"]["feedback_run_id"] == run["id"]
        refined_path = "/api/grouping-rules/" + improved.json()["id"]
        refined_validation = (await client.post(refined_path + "/validate", headers=alice)).json()["validation"]
        assert refined_validation["grouped"] == edited["grouped"] == 4
        assert refined_validation["membership_sha256"] != stats["membership_sha256"]
        assert (await approve(refined_path)).status_code == 200
        feedback_gateway = ScriptedGateway([ModelResponse(None, (ToolCall("feedback", "find_grouping_feedback",
            json.dumps({"source_id": str(seed.source_active), "rule_key": draft["rule_key"]})),)),
            ModelResponse("Retrieved the approved refinement.")])
        AgentRuntime(feedback_gateway, database_tools(settings)).run(scope, [], deadline=time.monotonic() + 5)
        feedback = json.loads(feedback_gateway.requests[1][0][-1]["content"])
        lesson = next(item for item in feedback if item.get("kind") == "approved_refinement")
        assert lesson["approved_version"] == 3 and lesson["review_reasons"] == ["Fixture correction"]
        assert lesson["validation"]["membership_sha256"] == refined_validation["membership_sha256"]

        candidate = await client.post(base, json={**draft, "rule_key": "TEXT-01",
            "description": "Group within account and channel by shared note words",
            "text_match": {"column": "notes", "threshold_percent": 66, "linkage": "connected_components"}}, headers=alice)
        assert candidate.status_code == 201
        text_rule = "/api/grouping-rules/" + candidate.json()["id"]
        assert (await client.post(text_rule + "/validate", headers=alice)).json()["validation"]["grouped"] == 3
        assert (await approve(text_rule)).status_code == 200
        text_run = (await client.post(text_rule + "/runs", headers=alice)).json()
        text_group, = text_run["groups"]
        assert [member["value"] for member in text_group["members"]] == [1, 2, 3]
        assert "similarity_links" not in text_run["original"]["groups"][0]
        text_run_path = "/api/grouping-runs/" + text_run["id"]
        bridge = {"group_id": text_group["id"], "member_id": text_group["members"][1]["id"], "reason": "Remove bridge"}
        assert (await client.post(text_run_path + "/removals", headers=alice, json=bridge)).status_code == 200
        disconnected = await client.post(text_run_path + "/submit", headers=alice, json={"reason": "Reviewed"})
        assert disconnected.status_code == 409
        assert "similarity linkage" in disconnected.json()["error"]["message"]

        parameterized = await client.post(base, headers=alice, json={**draft, "rule_key": "PARAMETER-DEMO",
            "eligibility": [{"column": "state", "equals": "R"},
                            {"column": "id", "comparison": "gte", "parameter": "minimum_id"}],
            "parameter": {"name": "minimum_id", "choices": [1, 4]}})
        assert parameterized.status_code == 201
        param_rule = "/api/grouping-rules/" + parameterized.json()["id"]
        validated = await client.post(param_rule + "/validate", headers=alice)
        assert [(variant["parameters"]["minimum_id"], variant["eligible"], variant["grouped"])
                for variant in validated.json()["validation"]["variants"]] == [(1, 7, 5), (4, 4, 2)]
        assert (await approve(param_rule)).status_code == 200
        assert (await client.post(param_rule + "/runs", headers=alice)).status_code == 422
        for unapproved in [True, 3, "4"]:
            invalid = await client.post(param_rule + "/runs", headers=alice, json={"parameters": {"minimum_id": unapproved}})
            assert invalid.status_code == 422
        validated_run = await client.post(param_rule + "/runs", headers=alice, json={"parameters": {"minimum_id": 4}})
        assert validated_run.status_code == 201 and validated_run.json()["original"]["parameters"] == {"minimum_id": 4}
        assert validated_run.json()["coverage"] == 0.5
        other_draft = await client.post(base, headers=alice, json={**draft, "rule_key": "BATCH-SECOND",
            "parameter": {"name": "minimum_id", "choices": [4]},
            "eligibility": [{"column": "id", "comparison": "gte", "parameter": "minimum_id"}]})
        other = "/api/grouping-rules/" + other_draft.json()["id"]
        assert (await client.post(other + "/validate", headers=alice)).status_code == 200
        assert (await approve(other)).status_code == 200
        batch_path = f"/api/sources/{seed.source_active}/grouping-batches"
        batch = {"batch_id": "fixture-day-1", "selections": {
            parameterized.json()["id"]: {"minimum_id": 4}, other_draft.json()["id"]: {"minimum_id": 4}}}
        initial_batch = await client.post(batch_path, headers=alice, json=batch)
        repeated_batch = await client.post(batch_path, headers=alice, json=batch)
        assert initial_batch.status_code == repeated_batch.status_code == 200, initial_batch.text
        assert repeated_batch.json() == initial_batch.json()
        assert initial_batch.json()["overlapping_memberships"] == 2
        assert initial_batch.json()["status"] == "requires_overlap_review"
        conflict = await client.post(batch_path, headers=alice, json={**batch, "selections": {
            **batch["selections"], parameterized.json()["id"]: {"minimum_id": 1}}})
        assert conflict.status_code == 409
        floor = await client.post(base, headers=alice, json={**draft, "rule_key": "COVERAGE-DEMO", "minimum_coverage_percent": 80})
        floor_rule = "/api/grouping-rules/" + floor.json()["id"]
        assert (await client.post(floor_rule + "/validate", headers=alice)).status_code == 200
        below_floor = await approve(floor_rule)
        assert below_floor.status_code == 409 and "minimum coverage" in below_floor.json()["error"]["message"]

        vector_draft = {**draft, "rule_key": "APPROVED-EMBEDDINGS",
            "semantic_match": {"vector_column": "embeddings", "provenance": "Synthetic fixture vectors",
                               "dimensions": 2, "threshold_percent": 75, "linkage": "connected_components"}}
        vector_rule = await client.post(base, headers=alice, json=vector_draft)
        assert vector_rule.status_code == 201
        vector_path = "/api/grouping-rules/" + vector_rule.json()["id"]
        validated_vectors = await client.post(vector_path + "/validate", headers=alice)
        assert validated_vectors.json()["validation"]["coverage"] == pytest.approx(4 / 7)
        assert (await approve(vector_path)).status_code == 200
        matched = (await client.post(vector_path + "/runs", headers=alice)).json()
        assert sorted([member["value"] for member in group["members"]] for group in matched["groups"]) == [[1, 2], [4, 5]]
        assert any(item["reason"] == "missing_embedding" for item in matched["unmatched_records"])
        mismatched = {**vector_draft, "semantic_match": {**vector_draft["semantic_match"], "dimensions": 3}}
        wrong_dimensions = (await client.post(base, headers=alice, json=mismatched)).json()["id"]
        assert (await client.post(f"/api/grouping-rules/{wrong_dimensions}/validate", headers=alice)).status_code == 422

        rights = await client.get(f"/api/sources/{seed.source_active}/grouping-permissions", headers=bob)
        assert rights.json()["approve"] is True and rights.json()["review"] is False
        governed = await client.post(base, headers=alice, json={**draft, "rule_key": "GOVERNED"})
        governed_rule = "/api/grouping-rules/" + governed.json()["id"]
        assert (await client.post(governed_rule + "/validate", headers=alice)).status_code == 200
        assert (await client.post(governed_rule + "/decision", headers=alice, json=approval)).status_code == 403
        assert (await client.post(governed_rule + "/decision", headers=bob, json=approval)).status_code == 409
        assert (await client.post(governed_rule + "/submit", headers=alice, json={"reason": "Ready for approval"})).status_code == 200
        assert (await client.post(governed_rule + "/validate", headers=alice)).status_code == 409
        assert (await client.post(governed_rule + "/decision", headers=bob, json=approval)).json()["status"] == "approved"
        governed_run = (await client.post(governed_rule + "/runs", headers=alice)).json()
        governed_path = "/api/grouping-runs/" + governed_run["id"]
        group = governed_run["groups"][0]
        remove = {"group_id": group["id"], "member_id": group["members"][0]["id"], "reason": "Reviewed exclusion"}
        decision = {"action": "approve", "reason": "Independent approval"}
        assert (await client.post(governed_path + "/removals", headers=bob, json=remove)).status_code == 403
        assert (await client.post(governed_path + "/removals", headers=alice, json=remove)).status_code == 200
        assert (await client.post(governed_path + "/decision", headers=bob, json=decision)).status_code == 409
        submitted = await client.post(governed_path + "/submit", headers=alice, json={"reason": "Membership reviewed"})
        assert submitted.json()["submitted"] is True
        assert (await client.post(governed_path + "/removals", headers=alice, json=remove)).status_code == 409
        assert (await client.post(governed_path + "/decision", headers=bob, json=decision)).json()["status"] == "approved"
