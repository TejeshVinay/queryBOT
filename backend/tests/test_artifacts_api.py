import sqlite3
import time
from datetime import datetime, timedelta, timezone
from io import BytesIO
from uuid import UUID

import pytest
import yaml
from openpyxl import load_workbook
from httpx import ASGITransport, AsyncClient
from sqlalchemy.orm import Session

from app.agent.database_tools import QueryArguments, database_tools
from app.contracts.enums import AuthKind, Role
from app.contracts.scope import RequestScope
from app.db import get_engine
from app.main import create_app
from app.persistence.models import QueryArtifact, Source
from app.persistence.repositories import SourceRepository
from scripts.cleanup_expired_results import cleanup
from tests.support import fixture_token


@pytest.mark.asyncio
async def test_artifact_owner_export_and_revocation(migrated_settings, seed, tmp_path):
    path = tmp_path / "data.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE records (name TEXT, private_note TEXT)")
        db.execute("INSERT INTO records VALUES ('=1+1', 'private')")
    config = tmp_path / "sources.yaml"
    config.write_text(yaml.safe_dump({"sources": {"ACTIVE_ALERT": {"kind": "sqlite",
        "database_path": str(path), "fixture_only": True}}}), encoding="utf8")
    settings = migrated_settings.model_copy(update={"source_config_path": str(config)})
    with Session(get_engine(settings)) as session:
        session.get(Source, seed.source_active).kind = "sqlite"
        session.commit()
    scope = RequestScope(user_id=seed.alice, workspace_id=seed.workspace_a,
                         roles=frozenset({Role.OWNER}), auth_kind=AuthKind.FIXTURE)
    tool = database_tools(settings).permitted(scope)["execute_sql"]
    observation = tool.execute(scope, QueryArguments(source_id=seed.source_active, sql="SELECT name FROM records"), time.monotonic()+5)
    url = "/api/artifacts/" + observation["artifact_id"]
    alice = {"Authorization": f"Bearer {fixture_token('alice')}", "X-Workspace-Id": str(seed.workspace_a)}
    bob = {"Authorization": f"Bearer {fixture_token('bob')}", "X-Workspace-Id": str(seed.workspace_a)}
    async with AsyncClient(transport=ASGITransport(app=create_app(settings)), base_url="http://test") as client:
        result = await client.get(url, headers=alice)
        assert result.status_code == 200 and result.json()["rows"] == [["=1+1"]]
        assert (await client.get(url + "?offset=1&limit=1", headers=alice)).json()["rows"] == []
        assert "'=1+1" in (await client.get(url + "/csv", headers=alice)).text
        exported = await client.get(url + "/xlsx", headers=alice)
        sheet = load_workbook(BytesIO(exported.content), data_only=False).active
        assert sheet["A2"].value == "'=1+1" and sheet["A2"].data_type == "s"
        assert (await client.get(url, headers=bob)).status_code == 404
        policy_url = f"/api/sources/{seed.source_active}/column-policy"
        policy = {"grant_epoch": 1, "tables": {"records": ["name"]}}
        assert (await client.put(policy_url, json=policy, headers=bob)).status_code == 403
        updated = await client.put(policy_url, json=policy, headers=alice)
        assert updated.status_code == 200 and updated.json()["grant_epoch"] == 2
        assert (await client.get(policy_url, headers=alice)).json()["tables"] == policy["tables"]
        assert (await client.put(policy_url, json=policy, headers=alice)).status_code == 409
        assert (await client.get(url, headers=alice)).status_code == 404

        from app.agent.database_tools import SchemaArguments
        from app.connectors.errors import ConnectorError

        tools = database_tools(settings).permitted(scope)
        schema = tools["search_schema"].execute(scope, SchemaArguments(source_id=seed.source_active),
                                                 time.monotonic() + 5)
        assert [col["name"] for col in schema[0]["columns"]] == ["name"]
        with pytest.raises(ConnectorError):
            tool.execute(scope, QueryArguments(source_id=seed.source_active,
                sql="SELECT name FROM records WHERE private_note = 'private'"), time.monotonic() + 5)
        visible = tool.execute(scope, QueryArguments(source_id=seed.source_active,
            sql="SELECT name FROM records"), time.monotonic() + 5)
        url = "/api/artifacts/" + visible["artifact_id"]
        assert (await client.get(url, headers=alice)).status_code == 200
        report = await client.post("/api/reports", headers=alice,
                                   json={"title": "Private fixture report", "artifact_id": visible["artifact_id"]})
        assert report.status_code == 201
        report_path = "/api/reports/" + report.json()["id"]
        assert (await client.get("/api/reports", headers=bob)).json() == []
        assert (await client.post(report_path + "/refresh", headers=bob)).status_code == 404
        dashboard_data = {"title": "Source evidence", "report_ids": [report.json()["id"]]}
        assert (await client.post("/api/dashboards", headers=bob, json=dashboard_data)).status_code == 404
        dashboard = (await client.post("/api/dashboards", headers=alice, json=dashboard_data)).json()
        dashboard_path = "/api/dashboards/" + dashboard["id"]
        assert (await client.get(dashboard_path, headers=bob)).status_code == 404
        assert (await client.get(dashboard_path, headers=alice)).json()["reports"][0]["title"] == "Private fixture report"
        with Session(get_engine(settings)) as session:
            artifact = session.get(QueryArtifact, UUID(visible["artifact_id"]))
            artifact.created_at = datetime.now(timezone.utc) - timedelta(seconds=settings.result_ttl_seconds + 1)
            session.commit()
        for suffix in ("", "/csv", "/xlsx"):
            assert (await client.get(url + suffix, headers=alice)).status_code == 404
        assert cleanup(settings, apply=False, limit=1) == 1
        assert cleanup(settings, apply=True, limit=1) == 1
        assert cleanup(settings, apply=False, limit=1) == 0
        assert (await client.get("/api/reports", headers=alice)).json()[0]["artifact_id"] is None
        with sqlite3.connect(path) as db:
            db.execute("UPDATE records SET name = 'current'")
        refreshed = await client.post(report_path + "/refresh", headers=alice)
        assert refreshed.status_code == 200 and refreshed.json()["artifact_id"] != visible["artifact_id"]
        output = await client.get("/api/artifacts/" + refreshed.json()["artifact_id"], headers=alice)
        assert output.json()["rows"] == [["current"]]
        visible = tool.execute(scope, QueryArguments(source_id=seed.source_active,
            sql="SELECT name FROM records"), time.monotonic() + 5)
        url = "/api/artifacts/" + visible["artifact_id"]
        with Session(get_engine(settings)) as session:
            SourceRepository.bump_grant_epoch(session, source_id=seed.source_active, workspace_id=seed.workspace_a)
            session.commit()
        assert (await client.get(url, headers=alice)).status_code == 404
        assert (await client.get("/api/reports", headers=alice)).json() == []
        assert (await client.post(report_path + "/refresh", headers=alice)).status_code == 404
        assert (await client.get(dashboard_path, headers=alice)).json()["unavailable_reports"] == 1
        assert (await client.delete(dashboard_path, headers=alice)).status_code == 204
        assert (await client.delete(report_path, headers=alice)).status_code == 204
