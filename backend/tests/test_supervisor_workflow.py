"""Exercise the real chat lifecycle and governed grouping on a disposable alert source."""
import json
import sqlite3
from io import BytesIO
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
import yaml
from httpx import ASGITransport, AsyncClient
from openpyxl import Workbook
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.gateway import ModelResponse, ScriptedGateway, ToolCall
from app.db import get_engine
from app.main import create_app
from app.persistence.models import Source
from tests.support import fixture_token
from tests.test_rule_imports import XLSX


@pytest.fixture
def alerts(migrated_settings, seed, tmp_path):
    path = tmp_path / "alerts.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE alerts(id INTEGER PRIMARY KEY, account TEXT, severity TEXT, amount INTEGER, ts TEXT)")
        db.executemany("INSERT INTO alerts VALUES (?,?,?,?,?)", [
            (i, "A" if i < 4 else "B", "HIGH", i * 50, f"2026-11-0{i}T00:00:00+00:00") for i in range(1, 6)])
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {
        "kind": "sqlite", "database_path": str(path), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config),
        "openrouter_api_key": SecretStr("test"), "openrouter_model": "test", "query_timeout_seconds": 3})
    with Session(get_engine(settings)) as session, session.begin():
        session.get(Source, seed.source_active).kind = "sqlite"
    return settings


def headers(seed, user="alice"):
    return {"Authorization": f"Bearer {fixture_token(user)}", "X-Workspace-Id": str(seed.workspace_a)}


def draft():
    return {"rule_key": "PAT", "description": "Joint triage of repeated high alerts", "table": "alerts",
            "record_id": "id", "keys": ["account", "severity"], "null_keys": "exclude",
            "minimum_size": 2, "eligibility": []}


def script(seed):
    source = str(seed.source_active)
    return [
        ModelResponse(None, (ToolCall("find", "discover_patterns", json.dumps({
            "source_id": source, "table": "alerts", "columns": ["account", "severity"]})),)),
        ModelResponse(None, (ToolCall("preview", "propose_grouping_rule", json.dumps({
            "source_id": source, "draft": draft()})),)),
        ModelResponse("A has three high alerts and B has two. Review the joint triage proposal."),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize("stream", [False, True])
async def test_discovery_then_preview(alerts, seed, monkeypatch, stream):
    gateway = ScriptedGateway(script(seed))
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *a, **kw: gateway)
    async with AsyncClient(transport=ASGITransport(app=create_app(alerts)), base_url="http://test",
                           headers=headers(seed)) as client:
        conversation = (await client.post("/api/conversations", json={"title": "Triage"})).json()["id"]
        path = f"/api/conversations/{conversation}/turns"
        response = await client.post(path + ("/stream" if stream else ""), json={
            "source_id": str(seed.source_active), "message": "Discover repeated alerts and propose grouping for joint triage"})
        assert response.status_code == 200, response.text
        if stream:
            frames = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
            assert frames[-1]["type"] == "complete", frames[-1]
            assert all("artifact_id" not in frame for frame in frames[:-1])
            result = frames[-1]["result"]
        else:
            result = response.json()
        events = [e for e in result["events"] if e["type"] == "tool_result"]
        assert [e["status"] for e in events] == ["success", "success"]
        assert events[1]["rule_proposal"]["exact_preview"]["status"] == "previewed"
        evidence = (await client.get("/api/artifacts/" + events[0]["artifact_id"])).json()
        assert [row[:3] for row in evidence["rows"]] == [["A", "HIGH", 3], ["B", "HIGH", 2]]
        proposal = events[1]["rule_proposal"]["draft"]
        assert proposal["evidence_ids"] == [evidence["id"]]
        base = f"/api/sources/{seed.source_active}/grouping-rules"
        saved = (await client.post(base, json=proposal)).json()
        assert saved["evidence"]["queries"][0]["sql"] == evidence["sql"]
        assert saved["evidence"]["requirement"].startswith("Discover repeated alerts")
        assert (await client.post(base, json={**proposal, "evidence_ids": [str(seed.bob)]})).status_code == 404


def test_source_lock_available_between_model_calls(alerts, seed, monkeypatch):
    """A concurrent administrator can lock the source during model I/O."""
    ready = Barrier(2)
    gateway = ScriptedGateway(script(seed))
    complete = gateway.complete

    def paused(*args, **kwargs):
        if len(gateway.requests) == 1:
            ready.wait(8)
            ready.wait(8)
        return complete(*args, **kwargs)

    gateway.complete = paused
    monkeypatch.setattr("app.routes.conversations.OpenRouterGateway", lambda *a, **kw: gateway)
    from fastapi.testclient import TestClient
    with TestClient(create_app(alerts), headers=headers(seed)) as client, ThreadPoolExecutor(1) as executor:
        chat = client.post("/api/conversations", json={"title": "Lock test"}).json()["id"]
        future = executor.submit(client.post, f"/api/conversations/{chat}/turns", json={
            "message": "Discover repeated alerts and propose grouping", "source_id": str(seed.source_active)})
        ready.wait(8)
        with Session(get_engine(alerts)) as session, session.begin():
            session.scalar(select(Source).where(Source.id == seed.source_active).with_for_update(nowait=True))
        ready.wait(8)
        result = future.result(timeout=10).json()
        assert any("rule_proposal" in event for event in result["events"])


@pytest.mark.asyncio
async def test_governed_revision_and_ranged_runs(alerts, seed):
    async with AsyncClient(transport=ASGITransport(app=create_app(alerts)), base_url="http://test",
                           headers=headers(seed)) as client:
        base = f"/api/sources/{seed.source_active}"
        reviewer = headers(seed, "bob")
        policy = {"expected_version": 0, "reviewers": [str(seed.alice)], "approvers": [str(seed.bob)]}
        assert (await client.put(base + "/grouping-review-policy", json=policy)).status_code == 200

        async def submit(spec):
            created = await client.post(base + "/grouping-rules", json=spec)
            assert created.status_code == 201, created.text
            path = "/api/grouping-rules/" + created.json()["id"]
            assert (await client.post(path + "/validate")).status_code == 200
            submitted = await client.post(path + "/submit", json={"reason": "Review the fixture"})
            assert submitted.status_code == 200
            return path, submitted.json()

        spec = {**draft(), "timestamp_column": "ts", "requirement": "Find repeated alerts",
                "output_fields": {"alert_id": "AlertID", "group_id": "GroupID", "reason": "Disposition"},
                "rationale": "Triage repeat alerts together"}
        path, first = await submit({**spec, "minimum_size": 4})
        decision = {"action": "approve", "reason": "Checked memberships"}
        assert (await client.post(path + "/decision", json=decision)).status_code == 403
        assert (await client.post(path + "/comments", headers=reviewer, json={"reason": "No groups"})).status_code == 200
        returned = await client.post(path + "/decision", headers=reviewer,
                                     json={"action": "request_revision", "reason": "Lower the minimum"})
        assert returned.json()["status"] == "revision_requested"
        assert returned.json()["validation"] == first["validation"]
        assert returned.json()["submission"]["comments"][0]["reason"] == "No groups"
        assert (await client.post(path + "/runs")).status_code == 409
        path, second = await submit({**spec, "revision_of": first["id"]})
        assert second["version"] == 2 and second["validation"]["grouped"] == 5
        assert (await client.post(path + "/runs")).status_code == 409
        assert (await client.post(path + "/decision", headers=reviewer, json=decision)).json()["status"] == "approved"
        period = {"start": "2026-11-02T05:30:00+05:30", "end": "2026-11-05T00:00:00Z"}
        for bounds, groups, unmatched in [
            ({"start": "2026-11-01T00:00:00Z", "end": "2026-11-06T00:00:00Z"}, [[1, 2, 3], [4, 5]], []),
            (period, [[2, 3]], [4]),
            ({**period, "start": "2026-11-02T00:00:01Z"}, [], [3, 4]),
            ({"start": "2026-12-01T00:00:00Z", "end": "2026-12-02T00:00:00Z"}, [], []),
        ]:
            response = await client.post(path + "/runs", json=bounds)
            assert response.status_code == 201, response.text
            run = (await client.get("/api/grouping-runs/" + response.json()["id"])).json()
            assert [[m["value"] for m in group["members"]] for group in run["groups"]] == groups
            assert [m["value"] for m in run["unmatched_records"]] == unmatched
            assert run["eligible"] == sum(map(len, groups)) + len(unmatched)
            assert run["original"]["rule_version"] == 2 and run["original"]["range"]["timestamp_column"] == "ts"
            exported = (await client.get(f"/api/grouping-runs/{run['id']}/output", headers=reviewer)).json()
            assert [item["AlertID"] for item in exported["rows"] if item["GroupID"] is None] == unmatched
            assert len(exported["rows"]) == run["eligible"] and exported["range"] == run["original"]["range"]
        for bad in [{"start": period["start"]}, {**period, "end": period["start"]},
                    {**period, "start": "2026-11-06T00:00:00Z"}, {**period, "end": "2026-11-05T00:00:00"},
                    {**period, "start": "bad"}, {**period, "timestamp_column": "amount"}]:
            assert (await client.post(path + "/runs", json=bad)).status_code == 422
        other, third = await submit({**spec, "rule_key": "OTHER", "keys": ["account"]})
        assert (await client.post(other + "/decision", headers=reviewer, json=decision)).status_code == 200
        batch = {**period, "batch_id": "range-1", "selections": {second["id"]: {}, third["id"]: {}}}
        response = await client.post(base + "/grouping-batches", json=batch)
        assert response.status_code == 200, response.text
        result = response.json()
        assert [json.loads(item["member_id"])[1] for item in result["overlap_preview"]] == [2, 3]
        assert result["unmatched_in_all_rules"] == 1
        assert (await client.post(base + "/grouping-batches", json={**batch, "end": "2026-11-06T00:00:00Z"})).status_code == 409
        with sqlite3.connect(yaml.safe_load(open(alerts.source_config_path))["sources"]["ACTIVE_ALERT"]["database_path"]) as db:
            db.execute("UPDATE alerts SET ts = NULL WHERE id = 2")
        missing = (await client.post(path + "/runs", json=period)).json()
        assert [m["value"] for m in missing["unmatched_records"]] == [3, 4]


@pytest.mark.asyncio
async def test_workbook_threshold_membership_and_outcome_checks(alerts, seed):
    book = Workbook()
    book.active.append(["Grouping ID", "Natural Language Grouping Rule", "Quantitative Attribute",
        "Comparison", "Threshold", "Membership Points", "Membership Threshold",
        "Expected Grouped Alerts", "Expected Groups", "Expected Alert IDs"])
    book.active.append(["EXACT", "At least 100, same account and severity, minimum two", "amount",
        ">=", 100, None, None, 4, 2, "2,3,4,5"])
    book.active.append(["FUZZY", "Use the specified graded amount rule, same account and severity, minimum two",
        "amount", None, None, "[[100,0],[200,1]]", .5, 2, 1, "4,5"])
    book.active.append(["AMBIGUOUS", "Group large amounts", "amount"])
    book.active.append(["MISMATCH", "At least 100, same account and severity, minimum two", "amount",
        ">=", 100, None, None, 5, 2, "1,2,3,4,5"])
    content = BytesIO()
    book.save(content)
    async with AsyncClient(transport=ASGITransport(app=create_app(alerts)), base_url="http://test",
                           headers=headers(seed)) as client:
        base = f"/api/sources/{seed.source_active}"
        policy = {"expected_version": 0, "reviewers": [str(seed.alice)], "approvers": [str(seed.bob)]}
        assert (await client.put(base + "/grouping-review-policy", json=policy)).status_code == 200
        imported = await client.post("/api/rule-imports", content=content.getvalue(), headers={"Content-Type": XLSX})
        assert imported.status_code == 201
        spec = {**draft(), "timestamp_column": "ts", "import_id": imported.json()["id"],
                "workbook_confirmed": True, "rationale": "Use the workbook's explicit boundaries for joint triage."}
        exact = {**spec, "rule_key": "EXACT", "import_position": 1,
                 "eligibility": [{"column": "amount", "comparison": "gte", "equals": 100}]}
        fuzzy = {**spec, "rule_key": "FUZZY", "import_position": 2,
                 "membership": {"column": "amount", "points": [[100, 0], [200, 1]], "threshold": .5}}
        for invalid in [{**exact, "eligibility": []}, {**fuzzy, "membership": {**fuzzy["membership"], "threshold": .9}},
                        {**spec, "import_position": 3, "rule_key": "AMBIGUOUS"}]:
            assert (await client.post(base + "/grouping-rules", json=invalid)).status_code == 422
        for candidate, expected in [(exact, [[2, 3], [4, 5]]), (fuzzy, [[4, 5]]),
                                    ({**exact, "rule_key": "MISMATCH", "import_position": 4}, None)]:
            created = await client.post(base + "/grouping-rules", json=candidate)
            assert created.status_code == 201, created.text
            path = "/api/grouping-rules/" + created.json()["id"]
            validation = (await client.post(path + "/validate")).json()["validation"]
            outcome = validation["expected_outcome"]
            submitted = await client.post(path + "/submit", json={"reason": "Review workbook"})
            if expected is None:
                assert outcome["status"] == "mismatch" and outcome["checks"]["expected_alert_ids"]["missing"] == ["1"]
                assert submitted.status_code == 422
                continue
            assert outcome["status"] == "match" and submitted.status_code == 200
            assert (await client.post(path + "/decision", headers=headers(seed, "bob"),
                                      json={"action": "approve", "reason": "Checked expected IDs"})).status_code == 200
            run = (await client.post(path + "/runs", json={})).json()
            assert [[m["value"] for m in g["members"]] for g in run["groups"]] == expected
            if candidate is fuzzy:
                assert [m["membership"] for m in run["unmatched_records"]] == [0, 0, .5]
                assert [m["membership"] for m in run["groups"][0]["members"]] == [1, 1]
                assert run["unmatched_records"][-1]["reason"] == "below_minimum"
